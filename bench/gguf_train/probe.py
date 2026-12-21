"""VOCA-99: load the stand's Nemotron GGUF packed through Unsloth and train a short LoRA on it.

uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py load|train
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import inspect
import json
import os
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
        "offload_layers": "auto",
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["load"])
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--max-seq-length", type=int, default=2048)
    parser.add_argument("--device-map", default=PER_LAYER_ON_CPU)
    args = parser.parse_args()

    phase_dir = OUT / args.command
    phase_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault(
        "UNSLOTH_COMPILE_LOCATION", str(OUT / "unsloth_compiled_cache")
    )
    log = (phase_dir / "stdout.log").open("w")
    sys.stdout = Tee(sys.__stdout__, log)  # type: ignore[assignment]
    sys.stderr = Tee(sys.__stderr__, log)  # type: ignore[assignment]

    result: dict[str, Any] = {"ok": False, "phase": "start"}
    code = 0
    try:
        result["versions"] = versions()
        run_load(args, phase_dir, result)
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001
        result["error"] = repr(exc)
        result["traceback"] = traceback.format_exc()
        print(result["traceback"], file=sys.stderr)
        code = 1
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
