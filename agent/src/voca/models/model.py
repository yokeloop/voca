from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

NAMES: tuple[str, ...] = ("llm", "decision", "asr", "tts")
PROCESS_MODELS = {"llm": "llm", "decision": "decision"}
LOAD_FIELDS = ("id", "path", "family", "task", "mode", "session_options")


class UnknownModel(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"неизвестная модель {name}: {' '.join(NAMES)}")


class ModelError(Exception):
    pass


@dataclass(frozen=True)
class AudioServer:
    url: str
    service: str
    config: Path


@dataclass(frozen=True)
class ModelState:
    name: str
    service: str
    loaded: bool
    pid: int | None
    vram_mib: int | None
    ram_mib: int | None


def resolve(names: Sequence[str]) -> tuple[str, ...]:
    if not names or "all" in names:
        return NAMES
    for name in names:
        if name not in NAMES:
            raise UnknownModel(name)
    return tuple(name for name in NAMES if name in names)


def view(states: Sequence[ModelState]) -> dict[str, object]:
    return {"models": [asdict(state) for state in states]}


def model_line(state: ModelState) -> str:
    return (
        f"{state.name}\t{'loaded' if state.loaded else 'unloaded'}"
        f"\tpid {state.pid or '-'}\tvram {state.vram_mib or '-'} MiB"
        f"\tram {state.ram_mib or '-'} MiB"
    )


def parse_gpu(text: str) -> dict[int, int]:
    gpu: dict[int, int] = {}
    for line in text.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 2:
            continue
        try:
            gpu[int(parts[0])] = int(parts[1])
        except ValueError:
            continue
    return gpu


def parse_rss(text: str) -> int | None:
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return None


def audio_loaded(body: object) -> dict[str, bool]:
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return {}
    loaded: dict[str, bool] = {}
    for entry in body["data"]:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            loaded[entry["id"]] = entry.get("loaded") is True
    return loaded


def load_body(config: object, model_id: str, config_name: str) -> dict[str, object]:
    models = config.get("models") if isinstance(config, dict) else None
    for entry in models if isinstance(models, list) else []:
        if isinstance(entry, dict) and entry.get("id") == model_id:
            return {field: entry[field] for field in LOAD_FIELDS if field in entry}
    raise ModelError(f"{model_id} нет в {config_name}")


class Models(Protocol):
    def running(self, name: str) -> bool: ...

    async def status(self, names: Sequence[str] = NAMES) -> list[ModelState]: ...

    async def unload(self, names: Sequence[str]) -> list[ModelState]: ...

    async def load(self, names: Sequence[str]) -> list[ModelState]: ...
