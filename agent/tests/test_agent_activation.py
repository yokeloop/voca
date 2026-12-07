import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from livekit.agents import StopResponse, llm, stt

from tests.test_agent_approval import (
    FakeSession,
    Stand,
    attach,
    request,
    settle,
    turn,
    until,
    waiting,
)
from tests.test_agent_turn import (
    SORTER_PROMPT,
    FakeSorter,
    final,
    kinds_of,
    make_agent,
    screened_source,
    texts,
)
from voca.conversation.agent import WAIT_TEXT, VocaAgent
from voca.conversation.verdict import Sorted

ACTIVE: dict[str, Any] = {
    "activation": True,
    "names": frozenset({"вока"}),
    "call_threshold": 0.5,
    "stop_phrases": frozenset({("отбой",), ("спасибо", "все")}),
    "idle_s": 30.0,
    "end_threshold": 0.6,
}
CALLED = Sorted("reply", 0.9, 40, call="call", call_confidence=0.8)
END = Sorted("reply", 0.9, 40, route="end", route_confidence=0.9)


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


async def stepped(
    agent: VocaAgent, events: list[stt.SpeechEvent | str]
) -> list[stt.SpeechEvent | str]:
    return [event async for event in agent._wait_step(screened_source(events))]


async def through(
    agent: VocaAgent, events: list[stt.SpeechEvent | str], speaking: bool
) -> list[stt.SpeechEvent | str]:
    return [
        event
        async for event in agent._screen(
            agent._wait_step(screened_source(events)), lambda: speaking
        )
    ]


def drops(events: Path) -> list[dict[str, object]]:
    if not events.exists():
        return []
    return [
        {key: row[key] for key in row if key not in ("ts", "session", "turn", "device")}
        for row in kinds_of(events, "wait_drop")
    ]


def test_wait_drops_without_name(tmp_path: Path) -> None:
    sorter = FakeSorter()
    agent, events = active_agent(tmp_path, sorter)
    out = asyncio.run(stepped(agent, [final("Какая погода завтра?")]))
    assert out == []
    assert sorter.seen == []
    assert drops(events) == [{"kind": "wait_drop", "stage": "name"}]
    assert agent.mode == "wait"


def test_wait_call_activates_plain(tmp_path: Path) -> None:
    text = "Вока, который час?"
    sorter = FakeSorter({text: CALLED})
    agent, events = active_agent(tmp_path, sorter)

    async def main() -> list[stt.SpeechEvent | str]:
        out = await through(agent, [final(text)], True)
        assert agent.passed == [(text, CALLED, "plain")]
        await agent.on_user_turn_completed(
            llm.ChatContext.empty(), llm.ChatMessage(role="user", content=[text])
        )
        return out

    out = asyncio.run(main())
    assert texts(out) == [text]
    assert agent.mode == "talk"
    assert modes(events) == [
        {"kind": "mode", "from": "wait", "to": "talk", "by": "call", "confidence": 0.8}
    ]
    assert sorter.calls == [True]
    assert sorter.seen[0]["имя агента"] == "вока"
    assert len(sorter.seen) == 1


def test_wait_call_activates_read(tmp_path: Path) -> None:
    text = "Вока, что там с задачей?"
    sorter = FakeSorter({text: CALLED})
    stand = Stand(tmp_path, sorter=sorter, agent_kwargs=ACTIVE)

    async def main() -> list[stt.SpeechEvent | str]:
        await request(stand, waiting("a"))
        out = await stepped(stand.agent, [final(text)])
        await turn(stand, text)
        await stand.agent.stop_delegation()
        return out

    out = asyncio.run(main())
    assert texts(out) == [text]
    assert sorter.asks[0] == "read"
    assert len(sorter.seen) == 1
    assert stand.agent.mode == "talk"


def test_wait_other_drops(tmp_path: Path) -> None:
    other = "Вока сегодня молодец"
    low = "Вока, ну и ну"
    sorter = FakeSorter(
        {
            other: Sorted("reply", 0.9, 40, call="other", call_confidence=0.9),
            low: Sorted("reply", 0.9, 40, call="call", call_confidence=0.3),
        }
    )
    agent, events = active_agent(tmp_path, sorter)
    out = asyncio.run(stepped(agent, [final(other), final(low)]))
    assert out == []
    assert drops(events) == [{"kind": "wait_drop", "stage": "model", "ms": 40}] * 2
    assert agent.mode == "wait"
    assert agent.passed == []


def test_wait_failure_activates(tmp_path: Path) -> None:
    text = "Вока, привет"
    agent, events = active_agent(tmp_path, FakeSorter())
    out = asyncio.run(stepped(agent, [final(text)]))
    assert texts(out) == [text]
    assert agent.mode == "talk"
    assert modes(events) == [
        {
            "kind": "mode",
            "from": "wait",
            "to": "talk",
            "by": "call",
            "fallback": "connection",
        }
    ]


def test_wait_disabled_activates(tmp_path: Path) -> None:
    text = "Вока, привет"
    agent, events = active_agent(tmp_path, None)
    out = asyncio.run(through(agent, [final(text)], True))
    assert texts(out) == [text]
    assert agent.mode == "talk"
    assert modes(events)[0]["fallback"] == "disabled"
    assert agent.passed == []


def test_wait_near_name_activates(tmp_path: Path) -> None:
    text = "Бока, который час?"
    sorter = FakeSorter({text: CALLED})
    agent, _ = active_agent(tmp_path, sorter)
    out = asyncio.run(stepped(agent, [final(text)]))
    assert texts(out) == [text]
    assert agent.mode == "talk"
    assert sorter.calls == [True]


def test_near_name_only_switches(tmp_path: Path) -> None:
    sorter = FakeSorter({"Бока.": CALLED})
    agent, _ = active_agent(tmp_path, sorter)
    out = asyncio.run(stepped(agent, [final("Бока.")]))
    assert out == []
    assert agent.mode == "talk"
    assert agent.passed == []


def test_name_only_switches(tmp_path: Path) -> None:
    sorter = FakeSorter({"Вока.": CALLED})
    agent, events = active_agent(tmp_path, sorter)
    out = asyncio.run(through(agent, [final("Вока.")], True))
    assert out == []
    assert agent.mode == "talk"
    assert [row["by"] for row in modes(events)] == ["call"]
    assert agent.passed == []
    assert agent.waited is None


def ended(
    stand: Stand, text: str, *, talk: bool = True
) -> tuple[bool, list[stt.SpeechEvent | str]]:
    async def main() -> tuple[bool, list[stt.SpeechEvent | str]]:
        if talk:
            stand.agent._set_mode("talk", "call")
        out = await stepped(stand.agent, [final(text)])
        try:
            await turn(stand, text)
        except StopResponse:
            stopped = True
        else:
            stopped = False
        await stand.agent.stop_delegation()
        return stopped, out

    return asyncio.run(main())


def test_end_route_returns_to_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Ну всё, пока."
    stand = Stand(tmp_path, sorter=FakeSorter({text: END}), agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    stopped, out = ended(stand, text)
    assert texts(out) == [text]
    assert stopped
    assert [call[0] for call in session.calls] == [WAIT_TEXT]
    assert session.replies == []
    assert stand.agent.mode == "wait"
    assert modes(stand.events)[-1] == {
        "kind": "mode",
        "from": "talk",
        "to": "wait",
        "by": "end",
        "confidence": 0.9,
    }


def test_end_route_below_threshold_talks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Ну всё, пока."
    low = Sorted("reply", 0.9, 40, route="end", route_confidence=0.5)
    stand = Stand(tmp_path, sorter=FakeSorter({text: low}), agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    stopped, _ = ended(stand, text)
    assert not stopped
    assert session.calls == []
    assert stand.agent.mode == "talk"


def test_end_route_ignored_when_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Ну всё, пока."
    stand = Stand(tmp_path, sorter=FakeSorter({text: END}))
    session = attach(monkeypatch, stand)
    stopped, _ = ended(stand, text, talk=False)
    assert not stopped
    assert session.calls == []
    assert stand.agent.mode == "off"
    assert modes(stand.events) == []


def test_stop_phrase_wins_only_over_failed_sort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    talk = Sorted("reply", 0.9, 40, route="talk", route_confidence=0.9)
    stand = Stand(tmp_path, sorter=FakeSorter({"Отбой.": talk}), agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    stopped, _ = ended(stand, "Отбой.")
    assert not stopped
    assert session.calls == []
    assert stand.agent.mode == "talk"


@pytest.mark.parametrize("text", ["Вока, отбой.", "Спасибо, всё."])
def test_stop_phrase_on_failed_sort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    stand = Stand(tmp_path, sorter=FakeSorter(), agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    stopped, _ = ended(stand, text)
    assert stopped
    assert [call[0] for call in session.calls] == [WAIT_TEXT]
    assert [row["by"] for row in modes(stand.events)] == ["call", "phrase"]
    assert "fallback" not in modes(stand.events)[-1]


def test_stop_phrase_without_sorter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand = Stand(tmp_path, agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    stopped, _ = ended(stand, "Отбой")
    assert stopped
    assert [call[0] for call in session.calls] == [WAIT_TEXT]
    assert stand.agent.mode == "wait"
    stopped, _ = ended(stand, "Отбой, а ещё вопрос")
    assert not stopped
    assert stand.agent.mode == "talk"


def test_end_left_to_open_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand = Stand(tmp_path, sorter=FakeSorter(), agent_kwargs=ACTIVE)
    session = attach(monkeypatch, stand)
    agent = stand.agent

    async def main() -> None:
        agent._set_mode("talk", "call")
        agent.stream = cast(Any, object())
        agent._end_turn("Пока.", END)
        agent._end_turn("Отбой", None)
        agent.stream = None
        await agent.stop_delegation()

    asyncio.run(main())
    assert agent.mode == "talk"
    assert session.calls == []
    assert [row["by"] for row in modes(stand.events)] == ["call"]


def test_announcement_wakes(tmp_path: Path) -> None:
    stand = Stand(tmp_path, sorter=FakeSorter(), agent_kwargs=ACTIVE)

    async def main() -> None:
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        assert stand.agent.mode == "talk"
        await stand.agent.stop_delegation()

    asyncio.run(main())
    assert [row["by"] for row in modes(stand.events)] == ["event"]


def test_sorter_row_without_text_in_wait(tmp_path: Path) -> None:
    text = "Вока, который час?"
    agent, events = active_agent(tmp_path, FakeSorter({text: CALLED}))

    async def main() -> None:
        await stepped(agent, [final(text)])
        await through(agent, [final("Расскажи подробнее")], True)

    asyncio.run(main())
    waited, screened = kinds_of(events, "sorter")
    assert waited["branch"] == "wait"
    assert "text" not in waited
    assert (waited["call"], waited["call_confidence"]) == ("call", 0.8)
    assert screened["branch"] == "stt"
    assert screened["text"] == "Расскажи подробнее"


def test_activation_off_is_unchanged(tmp_path: Path) -> None:
    sorter = FakeSorter()
    agent, _, events, _ = make_agent(
        tmp_path, sorter=sorter, sorter_prompt=SORTER_PROMPT
    )
    said = ["Какая погода завтра?", "Вока, привет", "отбой"]
    out = asyncio.run(stepped(agent, [final(text) for text in said]))
    assert texts(out) == said
    assert agent.mode == "off"
    assert sorter.seen == []
    assert modes(events) == []
    assert drops(events) == []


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
