import asyncio
import json
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import RunContext, ToolError
from livekit.agents.voice import AgentSession

from voca.conversation.route import FILLERS
from voca.tools.turn import Turns

SESSION = object()


def context(handle: str) -> RunContext[Any]:
    return cast(
        RunContext[Any],
        SimpleNamespace(speech_handle=SimpleNamespace(id=handle), session=SESSION),
    )


class Counter:
    def __init__(self, result: dict[str, Any] | None = None) -> None:
        self.calls = 0
        self.result = result or {"time": "14:35"}

    async def __call__(self) -> dict[str, Any]:
        self.calls += 1
        return self.result


def run(
    turns: Turns, handle: str, name: str, kind: str, args: dict[str, Any], call: Any
) -> str:
    return asyncio.run(turns.run(context(handle), name, kind, args, call))


def test_repeat_returns_cached() -> None:
    turns = Turns()
    counter = Counter()
    first = run(turns, "h1", "get_time", "time", {"timezone": "Asia/Tokyo"}, counter)
    second = run(
        turns,
        "h1",
        "get_time",
        "time",
        {"timezone": "Asia/Tokyo", "unused": None},
        counter,
    )
    assert counter.calls == 1
    assert json.loads(second) == {**json.loads(first), "repeated": True}


def test_new_turn_resets_cache() -> None:
    turns = Turns()
    counter = Counter()
    run(turns, "h1", "get_time", "time", {}, counter)
    run(turns, "h2", "get_time", "time", {}, counter)
    assert counter.calls == 2


def test_error_repeated() -> None:
    turns = Turns()
    calls: list[int] = []

    async def failing() -> dict[str, Any]:
        calls.append(1)
        raise ToolError("x")

    for _ in range(2):
        with pytest.raises(ToolError, match="x"):
            run(turns, "h1", "get_weather", "weather", {"city": None}, failing)
    assert calls == [1]


def test_skill_read_repeat_cached() -> None:
    turns = Turns()
    reader = Counter({"name": "alpha", "description": "Описание.", "body": "Тело."})
    first = run(turns, "h1", "skill_read", "skill", {"name": "alpha"}, reader)
    second = run(turns, "h1", "skill_read", "skill", {"name": "alpha"}, reader)
    assert reader.calls == 1
    assert json.loads(second) == {**json.loads(first), "repeated": True}


def test_skill_read_unknown_cached() -> None:
    turns = Turns()
    calls: list[int] = []

    async def failing() -> dict[str, Any]:
        calls.append(1)
        raise ToolError("Скилла beta нет в перечне")

    for _ in range(2):
        with pytest.raises(ToolError, match="нет в перечне"):
            run(turns, "h1", "skill_read", "skill", {"name": "beta"}, failing)
    assert calls == [1]


def test_filler_once_per_turn() -> None:
    turns = Turns()
    voiced: list[tuple[object, str, str]] = []

    def voice(session: AgentSession[Any], tool: str, text: str) -> None:
        voiced.append((session, tool, text))

    turns.voice = voice
    run(turns, "h1", "get_weather", "weather", {"city": "Москва"}, Counter())
    run(turns, "h1", "get_time", "time", {}, Counter())
    assert len(voiced) == 1
    session, tool, text = voiced[0]
    assert session is SESSION
    assert tool == "get_weather"
    assert text in FILLERS["weather"]
    run(turns, "h2", "get_time", "time", {}, Counter())
    assert len(voiced) == 2
    assert voiced[1][1] == "get_time"
    assert voiced[1][2] in FILLERS["time"]


def test_filler_recent_window() -> None:
    picked: list[str] = []

    def choose(options: Sequence[str]) -> str:
        assert not set(options) & set(picked[-5:])
        picked.append(options[0])
        return options[0]

    turns = Turns(choose)
    for n in range(6):
        run(turns, f"h{n}", "get_time", "time", {}, Counter())
    assert len(picked) == 6
    assert len(set(picked)) == 6


def test_filler_without_voice() -> None:
    turns = Turns()
    assert json.loads(run(turns, "h1", "get_time", "time", {}, Counter())) == {
        "time": "14:35"
    }


def test_memory_write_drops_read_cache() -> None:
    turns = Turns()
    reader = Counter({"entries": []})
    run(turns, "h1", "memory_read", "memory", {}, reader)
    run(turns, "h1", "memory_write", "memory_write", {"op": "add"}, Counter())
    second = run(turns, "h1", "memory_read", "memory", {}, reader)
    assert reader.calls == 2
    assert "repeated" not in json.loads(second)


def test_failed_memory_write_keeps_read_cache() -> None:
    turns = Turns()
    reader = Counter({"entries": []})

    async def failing() -> dict[str, Any]:
        raise ToolError("full")

    run(turns, "h1", "memory_read", "memory", {}, reader)
    with pytest.raises(ToolError, match="full"):
        run(turns, "h1", "memory_write", "memory_write", {"op": "add"}, failing)
    second = run(turns, "h1", "memory_read", "memory", {}, reader)
    assert reader.calls == 1
    assert json.loads(second)["repeated"] is True


def test_memory_write_is_not_cached() -> None:
    turns = Turns()
    outcomes: list[str] = ["full", "ok", "ok"]
    calls: list[str] = []

    async def write() -> dict[str, Any]:
        outcome = outcomes.pop(0)
        calls.append(outcome)
        if outcome == "full":
            raise ToolError("full")
        return {"ok": True}

    add = {"op": "add", "text": "Живёт в Нови-Саде", "section": "user"}
    with pytest.raises(ToolError, match="full"):
        run(turns, "h1", "memory_write", "memory_write", add, write)
    run(turns, "h1", "memory_write", "memory_write", {"op": "remove", "id": 3}, write)
    again = run(turns, "h1", "memory_write", "memory_write", add, write)
    assert calls == ["full", "ok", "ok"]
    assert "repeated" not in json.loads(again)


def test_memory_remove_twice_calls_twice() -> None:
    turns = Turns()
    writer = Counter({"ok": True})
    for _ in range(2):
        second = run(
            turns,
            "h1",
            "memory_write",
            "memory_write",
            {"op": "remove", "id": 2},
            writer,
        )
    assert writer.calls == 2
    assert "repeated" not in json.loads(second)
