import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import RunContext, StopResponse, ToolError

from tests.test_agent_approval import (
    FakeSession,
    Stand,
    notes,
    opened,
    turn,
    until,
)
from voca.conversation.agent import (
    MODEL_UNKNOWN,
    MODELS_FAILED,
    MODELS_LOAD_FAILED,
    MODELS_LOADED,
    MODELS_LOADING,
    MODELS_UNAVAILABLE,
    MODELS_UNLOAD_FAILED,
    MODELS_UNLOADING,
    VocaAgent,
    asleep_text,
)
from voca.models.model import NAMES, ModelError, ModelState


class FakeModels:
    def __init__(
        self,
        *,
        llm: bool = True,
        error: ModelError | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.live = {name: llm for name in NAMES}
        self.error = error
        self.gate = gate or opened()
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def running(self, name: str) -> bool:
        return self.live[name]

    def states(self, names: Sequence[str]) -> list[ModelState]:
        return [
            ModelState(name, name, self.live[name], None, None, None) for name in names
        ]

    async def status(self, names: Sequence[str] = NAMES) -> list[ModelState]:
        return self.states(names)

    async def unload(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("unload", tuple(names)))
        if self.error is not None:
            raise self.error
        for name in names:
            self.live[name] = False
        return self.states(names)

    async def load(self, names: Sequence[str]) -> list[ModelState]:
        self.calls.append(("load", tuple(names)))
        await self.gate.wait()
        if self.error is not None:
            raise self.error
        for name in names:
            self.live[name] = True
        return self.states(names)


def tool_ctx(session: FakeSession) -> RunContext[Any]:
    return cast(
        RunContext[Any],
        SimpleNamespace(
            function_call=SimpleNamespace(call_id="m1"),
            speech_handle=None,
            session=session,
        ),
    )


def model_rows(stand: Stand) -> list[dict[str, Any]]:
    return stand.all_rows("models")


def test_unload_says_then_unloads(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels()
        stand = Stand(tmp_path, models=models)
        session = FakeSession()
        result = await stand.agent.unload_models(tool_ctx(session))
        assert result.reply_required is False
        assert json.loads(str(result.output)) == {
            "event": "unloading",
            "models": list(NAMES),
        }
        assert session.calls == [(MODELS_UNLOADING, False, False)]
        await until(lambda: models.calls == [("unload", NAMES)])
        await until(lambda: bool(model_rows(stand)))
        row = model_rows(stand)[0]
        assert (row["action"], row["by"], row["error"]) == ("unload", "tool", None)
        assert row["names"] == list(NAMES)

    asyncio.run(main())


def test_unload_waits_for_playout(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels()
        stand = Stand(tmp_path, models=models)
        gate = asyncio.Event()
        session = FakeSession(gates=[gate])
        await stand.agent.unload_models(tool_ctx(session))
        for _ in range(50):
            await asyncio.sleep(0)
        assert models.calls == []
        gate.set()
        await until(lambda: models.calls == [("unload", NAMES)])

    asyncio.run(main())


def test_unload_one_and_unknown(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels()
        stand = Stand(tmp_path, models=models)
        await stand.agent.unload_models(tool_ctx(FakeSession()), "decision")
        await until(lambda: models.calls == [("unload", ("decision",))])
        with pytest.raises(ToolError, match=MODEL_UNKNOWN):
            await stand.agent.unload_models(tool_ctx(FakeSession()), "gpu")

    asyncio.run(main())


def test_unload_failure_spoken(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels(error=ModelError("llm: scripts/down.sh вернул 1: x"))
        stand = Stand(tmp_path, models=models)
        session = FakeSession()
        await stand.agent.unload_models(tool_ctx(session))
        await until(lambda: len(session.calls) == 2)
        assert session.calls[1] == (MODELS_UNLOAD_FAILED, True, False)
        await until(lambda: bool(model_rows(stand)))
        assert model_rows(stand)[0]["error"] == "llm: scripts/down.sh вернул 1: x"

    asyncio.run(main())


def test_load_models_returns_state(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels(llm=False)
        stand = Stand(tmp_path, models=models)
        output = json.loads(await stand.agent.load_models("llm"))
        assert output == {
            "models": [
                {
                    "name": "llm",
                    "service": "llm",
                    "loaded": True,
                    "pid": None,
                    "vram_mib": None,
                    "ram_mib": None,
                }
            ]
        }
        assert models.calls == [("load", ("llm",))]
        row = model_rows(stand)[0]
        assert (row["action"], row["by"], row["error"]) == ("load", "tool", None)

    asyncio.run(main())


def test_load_models_failure(tmp_path: Path) -> None:
    async def main() -> None:
        models = FakeModels(error=ModelError("audio не запущен: scripts/up.sh audio"))
        stand = Stand(tmp_path, models=models)
        with pytest.raises(ToolError, match=MODELS_FAILED):
            await stand.agent.load_models()
        assert model_rows(stand)[0]["error"] == "audio не запущен: scripts/up.sh audio"

    asyncio.run(main())


def test_no_models_unavailable(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        with pytest.raises(ToolError, match=MODELS_UNAVAILABLE):
            await stand.agent.unload_models(tool_ctx(FakeSession()))
        with pytest.raises(ToolError, match=MODELS_UNAVAILABLE):
            await stand.agent.load_models()

    asyncio.run(main())


def asleep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, models: FakeModels
) -> tuple[Stand, FakeSession]:
    stand = Stand(tmp_path, models=models)
    session = FakeSession()
    monkeypatch.setattr(VocaAgent, "session", property(lambda self: session))
    return stand, session


def spoken(session: FakeSession) -> list[str]:
    return [text for text, _, _ in session.calls]


def test_asleep_other_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        models = FakeModels(llm=False)
        stand, session = asleep(tmp_path, monkeypatch, models)
        with pytest.raises(StopResponse):
            await turn(stand, "Какая погода?")
        assert session.calls == [(asleep_text("загрузи"), True, False)]
        assert models.calls == []

    asyncio.run(main())


def test_asleep_wake_word(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        models = FakeModels(llm=False)
        stand, session = asleep(tmp_path, monkeypatch, models)
        with pytest.raises(StopResponse):
            await turn(stand, "Загрузи модели")
        await until(lambda: len(session.calls) == 2)
        assert spoken(session) == [MODELS_LOADING, MODELS_LOADED]
        assert models.calls == [("load", NAMES)]
        row = model_rows(stand)[0]
        assert (row["action"], row["by"], row["error"]) == ("load", "voice", None)
        assert row["names"] == list(NAMES)
        assert stand.agent.waking is False

    asyncio.run(main())


def test_asleep_while_waking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        gate = asyncio.Event()
        models = FakeModels(llm=False, gate=gate)
        stand, session = asleep(tmp_path, monkeypatch, models)
        with pytest.raises(StopResponse):
            await turn(stand, "загрузи", None)
        await until(lambda: models.calls == [("load", NAMES)])
        with pytest.raises(StopResponse):
            await turn(stand, "Загрузи всё", None)
        assert spoken(session) == [MODELS_LOADING, MODELS_LOADING]
        gate.set()
        await until(lambda: len(session.calls) == 3)
        assert models.calls == [("load", NAMES)]
        assert spoken(session)[-1] == MODELS_LOADED

    asyncio.run(main())


def test_asleep_wake_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        models = FakeModels(llm=False, error=ModelError("llm: scripts/up.sh вернул 1"))
        stand, session = asleep(tmp_path, monkeypatch, models)
        with pytest.raises(StopResponse):
            await turn(stand, "Загрузи")
        await until(lambda: len(session.calls) == 2)
        assert spoken(session) == [MODELS_LOADING, MODELS_LOAD_FAILED]
        await until(lambda: not stand.agent.waking)
        assert model_rows(stand)[0]["error"] == "llm: scripts/up.sh вернул 1"

    asyncio.run(main())


def test_awake_turn_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        models = FakeModels()
        stand, session = asleep(tmp_path, monkeypatch, models)
        turn_ctx = await turn(stand, "Какая погода?")
        assert notes(turn_ctx) == []
        assert session.calls == []
        assert models.calls == []

    asyncio.run(main())
