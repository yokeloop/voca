import json
from collections.abc import Sequence
from pathlib import Path

import pytest

import voca.__main__
from voca.config import Settings
from voca.models.model import NAMES, ModelError, ModelState


@pytest.fixture(autouse=True)
def state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "state"
    monkeypatch.setenv("VOCA_STATE_DIR", str(path))
    return path


def events(state: Path) -> list[dict[str, object]]:
    path = state / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class FakeModels:
    def __init__(self, error: ModelError | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def running(self, name: str) -> bool:
        return True

    def states(self, names: Sequence[str]) -> list[ModelState]:
        return [ModelState(name, name, False, None, None, None) for name in names]

    async def status(self, names: Sequence[str] = NAMES) -> list[ModelState]:
        self.calls.append(("status", tuple(names)))
        return self.states(names)

    async def unload(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("unload", tuple(names)))
        if self.error is not None:
            raise self.error
        return self.states(names)

    async def load(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("load", tuple(names)))
        if self.error is not None:
            raise self.error
        return self.states(names)


def install(monkeypatch: pytest.MonkeyPatch, models: FakeModels) -> None:
    def from_settings(settings: Settings) -> FakeModels:
        return models

    monkeypatch.setattr("voca.models.control.ModelControl.from_settings", from_settings)


def run_cli(monkeypatch: pytest.MonkeyPatch, *args: str) -> int | str | None:
    monkeypatch.setattr("sys.argv", ["voca", "models", *args])
    with pytest.raises(SystemExit) as stopped:
        voca.__main__.main()
    return stopped.value.code


def test_status_default(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state_dir: Path,
) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch) == 0
    assert models.calls == [("status", NAMES)]
    lines = capsys.readouterr().out.splitlines()
    assert [line.split("\t")[0] for line in lines] == list(NAMES)
    assert events(state_dir) == []


def test_unload_all(monkeypatch: pytest.MonkeyPatch, state_dir: Path) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "unload", "all") == 0
    assert models.calls == [("unload", NAMES)]
    rows = events(state_dir)
    assert len(rows) == 1
    assert rows[0]["kind"] == "models"
    assert rows[0]["action"] == "unload"
    assert rows[0]["by"] == "cli"
    assert rows[0]["session"] == "cli"
    assert rows[0]["names"] == list(NAMES)
    assert rows[0]["error"] is None


def test_load_all_writes_event(
    monkeypatch: pytest.MonkeyPatch, state_dir: Path
) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "load", "all") == 0
    rows = events(state_dir)
    assert len(rows) == 1
    assert rows[0]["action"] == "load"
    assert rows[0]["names"] == list(NAMES)
    assert rows[0]["error"] is None


def test_load_one(monkeypatch: pytest.MonkeyPatch) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "load", "llm") == 0
    assert models.calls == [("load", ("llm",))]


def test_unload_needs_names(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state_dir: Path,
) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "unload") == 2
    assert "назовите модели или all" in capsys.readouterr().err
    assert models.calls == []
    assert events(state_dir) == []


def test_unknown_model(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state_dir: Path,
) -> None:
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "unload", "gpu") == 2
    assert "voca models: неизвестная модель gpu" in capsys.readouterr().err
    assert models.calls == []
    assert events(state_dir) == []


def test_model_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state_dir: Path,
) -> None:
    models = FakeModels(ModelError("llm: scripts/up.sh вернул 1: нет ответа"))
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "load", "llm") == 1
    captured = capsys.readouterr()
    assert "voca models: llm: scripts/up.sh вернул 1: нет ответа" in captured.err
    assert captured.out.startswith("llm\tunloaded")
    rows = events(state_dir)
    assert len(rows) == 1
    assert rows[0]["action"] == "load"
    assert rows[0]["names"] == ["llm"]
    assert rows[0]["error"] == "llm: scripts/up.sh вернул 1: нет ответа"


def test_event_failure_keeps_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setenv("VOCA_STATE_DIR", str(tmp_path / "file" / "state"))
    models = FakeModels()
    install(monkeypatch, models)
    assert run_cli(monkeypatch, "unload", "all") == 0
    captured = capsys.readouterr()
    assert "событие models не записано" in captured.err
    assert len(captured.out.splitlines()) == 4


def test_bad_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("[models]\nunknown = 1\n", encoding="utf-8")
    monkeypatch.setenv("VOCA_CONFIG", str(config))
    assert run_cli(monkeypatch) == 2
    assert "voca models: конфиг не прочитан (" in capsys.readouterr().err
