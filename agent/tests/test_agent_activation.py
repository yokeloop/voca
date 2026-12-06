import asyncio
from pathlib import Path
from typing import Any, cast

from tests.test_agent_approval import (
    Stand,
    request,
    settle,
    until,
    waiting,
)
from tests.test_agent_turn import (
    SORTER_PROMPT,
    FakeSorter,
    kinds_of,
    make_agent,
)
from voca.conversation.agent import VocaAgent
from voca.conversation.verdict import Sorted

ACTIVE: dict[str, Any] = {
    "activation": True,
    "names": frozenset({"вока"}),
    "call_threshold": 0.5,
    "stop_phrases": frozenset({("отбой",), ("спасибо", "все")}),
    "idle_s": 30.0,
}
CALLED = Sorted("reply", 0.9, 40, call="call", call_confidence=0.8)


class Gate:
    def __init__(self) -> None:
        self.seen: list[float] = []
        self.opened = asyncio.Event()

    async def sleep(self, seconds: float) -> None:
        self.seen.append(seconds)
        await self.opened.wait()

    def release(self) -> None:
        self.opened.set()
        self.opened = asyncio.Event()


def active_agent(
    tmp_path: Path, sorter: FakeSorter | None, **extra: Any
) -> tuple[VocaAgent, Path]:
    agent, _, events, _ = make_agent(
        tmp_path,
        sorter=sorter,
        sorter_prompt=SORTER_PROMPT if sorter is not None else None,
        **{**ACTIVE, **extra},
    )
    return agent, events


def modes(events: Path) -> list[dict[str, object]]:
    if not events.exists():
        return []
    return [
        {key: row[key] for key in row if key not in ("ts", "session", "turn", "device")}
        for row in kinds_of(events, "mode")
    ]


def test_idle_returns_to_wait(tmp_path: Path) -> None:
    gate = Gate()
    agent, events = active_agent(tmp_path, FakeSorter(), sleep=gate.sleep)

    async def main() -> None:
        agent._set_mode("talk", "call")
        await until(lambda: gate.seen == [30.0])
        gate.release()
        await until(lambda: agent.mode == "wait")

    asyncio.run(main())
    assert gate.seen == [30.0]
    assert modes(events)[-1] == {
        "kind": "mode",
        "from": "talk",
        "to": "wait",
        "by": "idle",
    }
    assert agent.idle_task is None


def test_idle_activity_restarts_round(tmp_path: Path) -> None:
    gate = Gate()
    agent, events = active_agent(tmp_path, FakeSorter(), sleep=gate.sleep)

    async def main() -> None:
        agent._set_mode("talk", "call")
        await until(lambda: len(gate.seen) == 1)
        agent.activity += 1
        gate.release()
        await until(lambda: len(gate.seen) == 2)
        assert agent.mode == "talk"
        gate.release()
        await until(lambda: agent.mode == "wait")

    asyncio.run(main())
    assert [row["by"] for row in modes(events)] == ["call", "idle"]


def test_idle_paused_by_stream(tmp_path: Path) -> None:
    gate = Gate()
    agent, _ = active_agent(tmp_path, FakeSorter(), sleep=gate.sleep)

    async def main() -> None:
        agent._set_mode("talk", "call")
        agent.stream = cast(Any, object())
        await until(lambda: len(gate.seen) == 1)
        gate.release()
        await until(lambda: len(gate.seen) == 2)
        assert agent.mode == "talk"
        agent.stream = None
        gate.release()
        await until(lambda: agent.mode == "wait")

    asyncio.run(main())


def test_idle_paused_by_request(tmp_path: Path) -> None:
    gate = Gate()
    stand = Stand(
        tmp_path, sorter=FakeSorter(), agent_kwargs={**ACTIVE, "sleep": gate.sleep}
    )

    async def main() -> None:
        await request(stand, waiting("a"))
        stand.agent._set_mode("talk", "call")
        await until(lambda: len(gate.seen) == 1)
        gate.release()
        await until(lambda: len(gate.seen) == 2)
        await settle()
        assert stand.agent.mode == "talk"
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_same_mode_is_noop(tmp_path: Path) -> None:
    gate = Gate()
    agent, events = active_agent(tmp_path, FakeSorter(), sleep=gate.sleep)

    async def main() -> None:
        agent._set_mode("wait", "idle")
        await settle()

    asyncio.run(main())
    assert agent.mode == "wait"
    assert modes(events) == []
    assert agent.idle_task is None
    assert gate.seen == []
