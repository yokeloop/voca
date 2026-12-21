"""VOCA-99: load the stand's Nemotron GGUF packed through Unsloth and train a short LoRA on it.

uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py load|train
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.metadata
import inspect
import itertools
import json
import os
import resource
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Self, TextIO

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".local" / "gguf_train"
MODEL = Path(
    "~/models/unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf"
).expanduser()
PER_LAYER_ON_CPU = '{"model.embed_tokens_per_layer": "cpu", "": 0}'
LLAMA_CPP_TAG = "b12167"
ATTENTION = ["q_proj", "k_proj", "v_proj", "o_proj"]
TARGETS = {
    "attn-mlp": [*ATTENTION, "gate_proj", "up_proj", "down_proj"],
    "attn": ATTENTION,
}
PACKAGES = ("unsloth", "unsloth_zoo", "transformers", "trl", "peft", "gguf")


class Tee:
    def __init__(self, *streams: TextIO) -> None:
        self.streams = streams

    def write(self, data: str) -> int:
        for stream in self.streams:
            stream.write(data)
            stream.flush()
        return len(data)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()

    def isatty(self) -> bool:
        return False


class VramSampler:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.peak = 0

    def __enter__(self) -> Self:
        self.file = self.path.open("w")
        self.proc = subprocess.Popen(
            [
                "nvidia-smi",
                "--query-gpu=memory.used",
                "--format=csv,noheader,nounits",
                "-lms",
                "500",
            ],
            stdout=self.file,
        )
        return self

    def __exit__(self, *exc: object) -> None:
        self.proc.terminate()
        self.proc.wait()
        self.file.close()
        values = [int(line) for line in self.path.read_text().split() if line.isdigit()]
        self.peak = max(values, default=0)


def versions() -> dict[str, str]:
    importlib.import_module("unsloth")
    import torch

    found = {name: importlib.metadata.version(name) for name in PACKAGES}
    found["torch"] = torch.__version__
    found["cuda"] = str(torch.version.cuda)
    return found


def load_model(args: argparse.Namespace, result: dict[str, Any]) -> tuple[Any, Any]:
    from unsloth import FastLanguageModel

    result["signature"] = str(inspect.signature(FastLanguageModel.from_pretrained))
    call = {
        "model_name": str(args.model.parent),
        "gguf_file": args.model.name,
        "gguf_packed": True,
        "offload_layers": int(args.offload_layers)
        if args.offload_layers.isdigit()
        else args.offload_layers,
        "max_seq_length": args.max_seq_length,
    }
    device_map = json.loads(args.device_map)
    if device_map is not None:
        call["device_map"] = device_map
    result["call"] = call
    start = time.monotonic()
    model, tokenizer = FastLanguageModel.from_pretrained(**call)
    result["load_sec"] = round(time.monotonic() - start, 1)
    return model, tokenizer


def describe_model(model: Any, tokenizer: Any, result: dict[str, Any]) -> None:
    per_layer = [
        (name, p) for name, p in model.named_parameters() if "per_layer" in name
    ]
    result["per_layer_params"] = sum(p.numel() for _, p in per_layer)
    result["per_layer_devices"] = sorted({str(p.device) for _, p in per_layer})
    result["hf_device_map"] = getattr(model, "hf_device_map", None)
    result["total_params"] = sum(p.numel() for p in model.parameters())
    result["chat_template"] = bool(getattr(tokenizer, "chat_template", None))


def run_load(args: argparse.Namespace, phase_dir: Path, result: dict[str, Any]) -> None:
    import torch

    result["phase"] = "load"
    with VramSampler(phase_dir / "nvidia-smi.csv") as sampler:
        model, tokenizer = load_model(args, result)
    describe_model(model, tokenizer, result)
    result["torch_allocated_after_mib"] = torch.cuda.memory_allocated() // 2**20
    result["torch_max_allocated_mib"] = torch.cuda.max_memory_allocated() // 2**20
    result["smi_peak_mib"] = sampler.peak


def texts(tokenizer: Any, path: Path) -> list[str]:
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        sample = json.loads(line)
        messages = sample["messages"]
        for message in messages:
            for call in message.get("tool_calls", []):
                call["function"]["arguments"] = json.loads(
                    call["function"]["arguments"]
                )
        found.append(
            tokenizer.apply_chat_template(
                messages, tools=sample["tools"], tokenize=False
            )
        )
    return found


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(2**20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_train(
    args: argparse.Namespace, phase_dir: Path, result: dict[str, Any]
) -> None:
    import torch
    from datasets import Dataset
    from transformers import TrainerCallback
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel

    result["phase"] = "load"
    model, tokenizer = load_model(args, result)

    result["phase"] = "peft"
    peft_offload = {}
    if args.peft_offload_layers is not None:
        peft_offload["offload_layers"] = args.peft_offload_layers
    result["peft_offload"] = peft_offload
    model = FastLanguageModel.get_peft_model(
        model,
        **peft_offload,
        r=args.rank,
        lora_alpha=args.rank,
        lora_dropout=0,
        target_modules=TARGETS[args.modules],
        use_gradient_checkpointing="unsloth",
        random_state=3407,
    )
    targets = model.peft_config["default"].target_modules
    result["target_modules"] = targets if isinstance(targets, str) else sorted(targets)
    result["trainable_params"] = sum(
        p.numel() for p in model.parameters() if p.requires_grad
    )

    result["phase"] = "data"
    rows = texts(tokenizer, args.data)
    lengths = [len(tokenizer(text=text)["input_ids"]) for text in rows]
    result["samples"] = len(rows)
    result["tokens"] = lengths
    result["max_tokens"] = max(lengths)
    result["over_limit"] = sum(n > args.max_seq_length for n in lengths)
    result["sample_text"] = rows[0]
    dataset = Dataset.from_list([{"text": text} for text in rows])

    result["phase"] = "train"
    marks: list[float] = []

    class StepTimes(TrainerCallback):
        def on_step_end(self, *_: Any, **__: Any) -> None:
            marks.append(time.monotonic())

    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=dataset,
        callbacks=[StepTimes()],
        args=SFTConfig(
            dataset_text_field="text",
            max_length=args.max_seq_length,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=1,
            max_steps=args.steps,
            learning_rate=2e-4,
            optim="adamw_8bit",
            logging_steps=1,
            seed=3407,
            output_dir=str(phase_dir / "trainer"),
            report_to="none",
        ),
    )
    if "input_ids" in trainer.train_dataset.column_names:
        result["trained_tokens"] = [
            len(ids) for ids in trainer.train_dataset["input_ids"]
        ]
    torch.cuda.reset_peak_memory_stats()
    start = time.monotonic()
    sampler = VramSampler(phase_dir / "nvidia-smi.csv")
    try:
        with sampler:
            trainer.train()
    finally:
        result["torch_max_allocated_mib"] = torch.cuda.max_memory_allocated() // 2**20
        result["smi_peak_mib"] = sampler.peak
    result["train_sec"] = round(time.monotonic() - start, 1)
    steps = [start, *marks]
    durations = [b - a for a, b in itertools.pairwise(steps)]
    result["steps"] = len(marks)
    result["loss"] = [
        entry["loss"] for entry in trainer.state.log_history if "loss" in entry
    ]
    result["step_sec"] = [round(d, 2) for d in durations]
    result["first_step_sec"] = round(durations[0], 2)
    result["sec_per_step"] = round(sum(durations[1:]) / len(durations[1:]), 2)
    if args.no_save:
        return

    result["phase"] = "save_peft"
    peft_dir = OUT / "train" / "peft"
    model.save_pretrained(str(peft_dir))
    tokenizer.save_pretrained(str(peft_dir))

    result["phase"] = "save_gguf"
    llama_cpp = Path(os.environ["UNSLOTH_LLAMA_CPP_PATH"])
    commit = subprocess.run(
        ["git", "-C", str(llama_cpp), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    tag = subprocess.run(
        ["git", "-C", str(llama_cpp), "rev-parse", f"{LLAMA_CPP_TAG}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    result["llama_cpp_commit"] = commit
    result["llama_cpp_pinned"] = commit == tag
    gguf_dir = OUT / "train" / "lora_gguf"
    model.save_pretrained_gguf(
        str(gguf_dir), tokenizer, save_method="lora", quantization_method="q8_0"
    )
    (adapter,) = gguf_dir.glob("*.gguf")
    result["adapter"] = {
        "path": str(adapter),
        "bytes": adapter.stat().st_size,
        "sha256": sha256(adapter),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["load", "train"])
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--max-seq-length", type=int, default=2048)
    parser.add_argument("--device-map", default=PER_LAYER_ON_CPU)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument(
        "--data", type=Path, default=ROOT / "bench/gguf_train/data/train.jsonl"
    )
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--modules", choices=list(TARGETS), default="attn-mlp")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--offload-layers", default="auto")
    parser.add_argument("--peft-offload-layers", type=int)
    parser.add_argument("--out")
    args = parser.parse_args()

    phase_dir = OUT / (args.out or args.command)
    phase_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault(
        "UNSLOTH_COMPILE_LOCATION", str(OUT / "unsloth_compiled_cache")
    )
    os.environ.setdefault("UNSLOTH_LLAMA_CPP_PATH", str(OUT / "llama.cpp"))
    os.environ.setdefault("UNSLOTH_AUTO_INSTALL", "0")
    log = (phase_dir / "stdout.log").open("w")
    sys.stdout = Tee(sys.__stdout__, log)  # type: ignore[assignment]
    sys.stderr = Tee(sys.__stderr__, log)  # type: ignore[assignment]

    result: dict[str, Any] = {"ok": False, "phase": "start"}
    code = 0
    try:
        result["versions"] = versions()
        if args.command == "load":
            run_load(args, phase_dir, result)
        else:
            run_train(args, phase_dir, result)
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001
        result["error"] = repr(exc)
        result["traceback"] = traceback.format_exc()
        print(result["traceback"], file=sys.stderr)
        code = 1
    result["max_rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    (phase_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    )
    print(
        json.dumps(
            {k: v for k, v in result.items() if k != "traceback"}, ensure_ascii=False
        )
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
