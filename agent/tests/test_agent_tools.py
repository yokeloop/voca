import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import StopResponse, ToolError
from livekit.agents.voice import AgentSession

from tests.test_agent_approval import (
    APPROVAL,
    READ,
    READ_TEXT,
    FakeSession,
    FakeSorter,
    Stand,
    asking,
    attach,
    ctx,
    facts,
    finished,
    play,
    request,
    settle,
    sorted_,
    stopped,
    turn,
    until,
    waiting,
)
from tests.test_agent_models import FakeModels, tool_ctx
from voca.clientio.browser import BrowserError
from voca.conversation.agent import (
    APPROVAL_GONE,
    BROWSER_UNAVAILABLE,
    DELEGATE_UNAVAILABLE,
    DENIED_NOTE,
    LEAVE_FAILED,
    LEAVING,
    MICROPHONE_OFF,
    NOT_ANSWERABLE,
    NOT_STEERABLE,
    TASK_AMBIGUOUS,
    TASK_CLOSED,
    VocaAgent,
)
from voca.delegation.danger import Danger
from voca.delegation.events import Event, EventKind, EventState, arrival
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import RunState, Step


def running(key: str, created_at: float = 1.0) -> Task:
    return Task(
        key,
        f"Поручение {key}",
        TaskStatus.RUNNING,
        created_at=created_at,
        run_id=f"run_{key}",
    )


def test_tool_names(tmp_path: Path) -> None:
    stand = Stand(tmp_path)
    names = {tool.info.name for tool in stand.agent.tools}
    assert names == {
        "delegate",
        "list_tasks",
        "task_status",
        "list_notifications",
        "cancel_task",
        "steer_task",
        "unload_models",
        "load_models",
        "mute_microphone",
        "skill_write",
    }
    assert "leave_room" not in names
    assert not any("approve" in name for name in names)


def test_list_tasks_open_and_recent(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        for n in range(7):
            stand.put(finished(f"done{n}", created_at=float(n)))
        stand.put(running("b", created_at=20.0))
        stand.put(waiting("a", created_at=10.0))
        listed = json.loads(await stand.agent.list_tasks())["tasks"]
        assert [task["id"] for task in listed] == [
            "a",
            "b",
            "done6",
            "done5",
            "done4",
            "done3",
            "done2",
        ]
        assert listed[0]["status"] == "waiting_approval"
        assert "approval" not in listed[0]
        assert listed[2]["result"] == "Ответ."

    asyncio.run(main())


def test_list_tasks_now(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a"))
        stand.put(running("b", created_at=2.0))
        stand.put(finished("c", created_at=3.0))
        for step in (
            Step(
                0, "tool.started", "read_file", "разбираюсь с test_agent.py", None, 4.0
            ),
            Step(1, "tool.completed", "read_file", "", False, 5.0),
        ):
            await stand.repo.add_step("a", step)
        await stand.repo.add_step(
            "c", Step(0, "tool.started", "terminal", "ls", None, 4.0)
        )
        listed = json.loads(await stand.agent.list_tasks())["tasks"]
        views = {task["id"]: task for task in listed}
        assert views["a"]["now"] == "read_file: разбираюсь с test_agent.py"
        assert "now" not in views["b"]
        assert "now" not in views["c"]

    asyncio.run(main())


def test_task_status_steps_and_elapsed(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a", created_at=1.0))
        await stand.repo.add_step(
            "a", Step(3, "reasoning.available", None, "мысль", None, 4.0)
        )
        await stand.repo.add_step(
            "a", Step(5, "tool.started", "terminal", "pytest", None, 8.0)
        )
        output = json.loads(await stand.agent.task_status())
        assert output["id"] == "a"
        assert output["status"] == "running"
        assert output["elapsed_s"] == 9
        assert output["now"] == "terminal: pytest"
        assert output["steps"] == [
            {"kind": "reasoning.available", "preview": "мысль", "ago_s": 6},
            {
                "kind": "tool.started",
                "tool": "terminal",
                "preview": "pytest",
                "ago_s": 2,
            },
        ]

    asyncio.run(main())


def test_task_status_closed(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a"))
        with pytest.raises(ToolError, match=TASK_CLOSED):
            await stand.agent.task_status("a")

    asyncio.run(main())


def test_task_status_ambiguous(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("call_a1"))
        stand.put(running("call_b2", created_at=2.0))
        with pytest.raises(ToolError, match=TASK_AMBIGUOUS):
            await stand.agent.task_status()

    asyncio.run(main())


def test_list_tasks_clips_result(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a", "слово " * 3800))
        [task] = json.loads(await stand.agent.list_tasks())["tasks"]
        assert 0 < len(task["result"]) <= 300

    asyncio.run(main())


def test_list_tasks_marks_denied(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a"))
        stand.put(finished("b", created_at=2.0))
        stand.repo.events = {
            ("a", "approval", "p1"): Event(
                "a",
                EventKind.APPROVAL,
                "p1",
                EventState.CLOSED,
                1.0,
                2.0,
                Danger.HIGH,
                closed_reason="denied",
                id=1,
            ),
        }
        listed = json.loads(await stand.make_agent().list_tasks())["tasks"]
        views = {task["id"]: task for task in listed}
        assert views["a"]["status"] == "succeeded"
        assert views["a"]["approval"] == "denied"
        assert "approval" not in views["b"]

    asyncio.run(main())


def test_list_tasks_waiting_after_deny_stays_waiting(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(waiting("a", {**APPROVAL, "request_id": "p2"}))
        stand.repo.events = {
            ("a", "approval", "p1"): Event(
                "a",
                EventKind.APPROVAL,
                "p1",
                EventState.CLOSED,
                1.0,
                2.0,
                Danger.HIGH,
                closed_reason="denied",
                id=1,
            ),
            ("a", "approval", "p2"): Event(
                "a",
                EventKind.APPROVAL,
                "p2",
                EventState.ARRIVED,
                3.0,
                3.0,
                Danger.HIGH,
                id=2,
            ),
        }
        [view] = json.loads(await stand.agent.list_tasks())["tasks"]
        assert view["status"] == "waiting_approval"
        assert "approval" not in view

    asyncio.run(main())


def test_list_notifications_open_events(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(waiting("a"))
        stand.put(finished("b"))
        stand.repo.events = {
            ("a", "approval", "r1"): Event(
                "a",
                EventKind.APPROVAL,
                "r1",
                EventState.ARRIVED,
                1.0,
                1.0,
                Danger.HIGH,
                id=1,
            ),
            ("b", "result", ""): Event(
                "b", EventKind.RESULT, "", EventState.ARRIVED, 2.0, 2.0, id=2
            ),
            ("b", "failure", ""): Event(
                "b",
                EventKind.FAILURE,
                "",
                EventState.CLOSED,
                0.5,
                3.0,
                closed_reason="delivered",
                id=3,
            ),
        }
        listed = json.loads(await stand.agent.list_notifications())
        assert list(listed) == ["notifications"]
        first, second = listed["notifications"]
        assert first == {
            "id": "1",
            "task": "a",
            "kind": "approval",
            "state": "arrived",
            "age_s": 9,
            "text": "Удали каталог /tmp/x",
            "danger": "high",
        }
        assert second == {
            "id": "2",
            "task": "b",
            "kind": "result",
            "state": "arrived",
            "age_s": 8,
            "text": "t",
            "result": "Ответ.",
        }

    asyncio.run(main())


def test_list_notifications_unavailable(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.agent.delegation = None
        with pytest.raises(ToolError, match=DELEGATE_UNAVAILABLE):
            await stand.agent.list_notifications()

    asyncio.run(main())


def test_cancel_task(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        stand.open()
        stand.put(running("a"))
        stand.backend.stops = [RunState("run_a", TaskStatus.FAILED, error="cancelled")]
        output = json.loads(await stand.agent.cancel_task())
        assert output["id"] == "a"
        assert output["status"] == "failed"
        assert output["error"] == "отменено пользователем"
        assert stand.backend.stopped == [("run_a", "user")]
        assert stand.repo.tasks["a"].delivered_at is not None
        await settle()
        assert session.calls == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_cancel_task_ambiguous(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("call_a1"))
        stand.put(running("call_b2", created_at=2.0))
        stand.backend.stops = [
            RunState("run_call_b2", TaskStatus.FAILED, error="cancelled")
        ]
        with pytest.raises(ToolError, match=TASK_AMBIGUOUS):
            await stand.agent.cancel_task()
        with pytest.raises(ToolError, match=TASK_AMBIGUOUS):
            await stand.agent.cancel_task("call_")
        await stand.agent.cancel_task("call_b")
        assert stand.backend.stopped == [("run_call_b2", "user")]
        assert stand.repo.tasks["call_b2"].status == TaskStatus.FAILED
        assert stand.repo.tasks["call_a1"].status == TaskStatus.RUNNING

    asyncio.run(main())


def test_cancel_closed_task(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a"))
        with pytest.raises(ToolError, match=TASK_CLOSED):
            await stand.agent.cancel_task("a")
        assert stand.backend.stopped == []

    asyncio.run(main())


def test_steer_task(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a"))
        output = json.loads(await stand.agent.steer_task("добавь b.txt"))
        assert output == {"id": "a", "event": "steered", "accepted": True}
        assert stand.backend.steers == [("run_a", "добавь b.txt")]

    asyncio.run(main())


def test_steer_not_running(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(waiting("a"))
        with pytest.raises(ToolError, match=NOT_STEERABLE):
            await stand.agent.steer_task("добавь b.txt")
        assert stand.backend.steers == []

    asyncio.run(main())


def test_approve_from_page(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        result = await stand.agent.approve_from_page("a", "p1", "once")
        assert result == {"ok": True}
        assert stand.backend.approved == [("run_a", "once", APPROVAL)]
        assert facts(stand.agent.chat_ctx)[-1] == (
            "list_tasks",
            {"id": "a", "event": "approved", "by": "button"},
        )
        rows = [row for row in stand.rows("a") if "approval" in row]
        assert [(row["approval"], row["by"]) for row in rows] == [("once", "button")]
        await until(lambda: len(session.calls) == 2)
        await settle()
        assert session.calls[1] == ("Разрешил.", True, False)
        assert session.replies == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_again_after_deny(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        assert await stand.agent.approve_from_page("a", "p1", "deny") == {"ok": True}
        assert facts(stand.agent.chat_ctx)[-1] == (
            "list_tasks",
            {"id": "a", "event": "denied", "by": "button", "note": DENIED_NOTE},
        )
        assert stand.repo.events[("a", "approval", "p1")].closed_reason == "denied"
        stand.backend.created = ["run_b"]
        stand.backend.runs["run_b"] = [RunState("run_b", TaskStatus.RUNNING)]
        handle = SimpleNamespace(interrupted=False)
        await stand.agent.delegate(ctx("b", handle), "Удали каталог /tmp/x")
        assert "b" in stand.repo.tasks
        assert ("b", "Удали каталог /tmp/x") in stand.backend.posts
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_approve_from_page_second_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Да.": sorted_()})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a"))
        await request(stand, waiting("b", created_at=2.0))
        result = await stand.agent.approve_from_page("b", "p1", "deny")
        assert result == {"ok": True}
        assert stand.backend.approved == [("run_b", "deny", APPROVAL)]
        assert stand.agent.waiting["a"] == "p1"
        pairs = await stand.agent._requests()
        assert [event.tool_call_id for event, _ in pairs] == ["a"]
        await stopped(stand, READ_TEXT)
        for _ in range(2):
            await play(session)
            await stopped(stand, "Да.")
        assert stand.backend.approved == [
            ("run_b", "deny", APPROVAL),
            ("run_a", "once", APPROVAL),
        ]
        assert sorter.asks == ["read", "stream", "stream"]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_approve_from_page_wrong_request(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(waiting("a"))
        result = await stand.agent.approve_from_page("a", "old", "once")
        assert result == {"ok": False, "error": APPROVAL_GONE}
        assert stand.backend.approved == []

    asyncio.run(main())


def test_cancel_from_page(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        stand.open()
        stand.put(running("a"))
        stand.backend.stops = [RunState("run_a", TaskStatus.FAILED, error="cancelled")]
        assert await stand.agent.cancel_from_page("a") == {"ok": True}
        await until(lambda: bool(facts(stand.agent.chat_ctx)))
        assert facts(stand.agent.chat_ctx)[-1] == (
            "list_tasks",
            {
                "id": "a",
                "event": "cancelled",
                "by": "button",
                "status": "failed",
                "error": "отменено пользователем",
            },
        )
        assert stand.repo.tasks["a"].delivered_at is not None
        await settle()
        assert session.calls == []
        assert await stand.agent.cancel_from_page("a") == {
            "ok": False,
            "error": TASK_CLOSED,
        }
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_steer_wrong_state_with_id(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(waiting("a"))
        stand.put(running("b", created_at=2.0))
        with pytest.raises(ToolError, match=NOT_STEERABLE):
            await stand.agent.steer_task("добавь b.txt", "a")
        assert stand.backend.steers == []

    asyncio.run(main())


QUESTION_VIEW = {
    "question": "Какой цвет выбрать: красный или синий?",
    "choices": ["красный", "синий"],
}


def test_steer_task_refuses_question(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(asking("a"))
        with pytest.raises(ToolError, match=NOT_ANSWERABLE):
            await stand.agent.steer_task("синий")
        assert stand.backend.clarified == []
        assert stand.backend.steers == []
        assert "p1" not in stand.agent.replied_questions
        assert "Hermes всё ещё ждёт ответа" in NOT_ANSWERABLE
        assert "не вызывай ни delegate, ни steer_task" in NOT_ANSWERABLE

    asyncio.run(main())


def test_steer_running_beside_question(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a"))
        stand.put(asking("b", created_at=2.0))
        output = json.loads(await stand.agent.steer_task("синий"))
        assert output == {"id": "a", "event": "steered", "accepted": True}
        assert stand.backend.steers == [("run_a", "синий")]
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_steer_task_never_clarifies_late_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a"))
        assert stand.agent.delegation is not None
        listed = await stand.agent.delegation.repo.list_open()

        async def stale() -> list[Task]:
            stand.put(asking("a"))
            return listed

        monkeypatch.setattr(stand.agent.delegation.repo, "list_open", stale)
        with pytest.raises(ToolError, match=NOT_STEERABLE):
            await stand.agent.steer_task("синий")
        assert stand.backend.clarified == []
        assert stand.backend.steers == []

    asyncio.run(main())


def test_steer_question_by_id_refused(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(running("a"))
        stand.put(asking("b", created_at=2.0))
        with pytest.raises(ToolError, match=NOT_ANSWERABLE):
            await stand.agent.steer_task("синий", "b")
        assert stand.backend.steers == []
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_list_tasks_question(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(asking("a"))
        stand.put(running("b", created_at=2.0))
        listed = json.loads(await stand.agent.list_tasks())["tasks"]
        assert listed[0]["question"] == QUESTION_VIEW
        assert "question" not in listed[1]

    asyncio.run(main())


def test_task_status_question(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(asking("a"))
        view = json.loads(await stand.agent.task_status())
        assert view["question"] == QUESTION_VIEW

    asyncio.run(main())


def test_list_notifications_question(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = stand.put(asking("a"))
        await stand.repo.save(task, 1.0, arrival(task, 1.0))
        (notification,) = json.loads(await stand.agent.list_notifications())[
            "notifications"
        ]
        assert notification["kind"] == "question"
        assert notification["question"] == QUESTION_VIEW["question"]
        assert notification["choices"] == QUESTION_VIEW["choices"]
        assert "result" not in notification
        assert "error" not in notification

    asyncio.run(main())


def test_delegate_description(tmp_path: Path) -> None:
    stand = Stand(tmp_path)
    tool = next(tool for tool in stand.agent.tools if tool.info.name == "delegate")
    assert "код, репозитории, файлы, серверы, логи, исследования, длинные тексты" in (
        tool.info.description or ""
    )


def test_say_filler(tmp_path: Path) -> None:
    stand = Stand(tmp_path)
    session = FakeSession()
    stand.agent.say_filler(cast(AgentSession[Any], session), "get_time", "Секунду.")
    assert session.calls == [("Секунду.", True, False)]
    assert stand.agent.code_said is not None
    assert stand.agent.code_said[0] == "Секунду."
    assert [(row["tool"], row["text"]) for row in stand.all_rows("filler")] == [
        ("get_time", "Секунду.")
    ]
    closing = cast(AgentSession[Any], FakeSession(closing=True))
    stand.agent.say_filler(closing, "get_time", "Минутку.")
    assert len(stand.all_rows("filler")) == 1


class FakeBrowser:
    def __init__(
        self,
        connected: bool = True,
        error: BrowserError | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.linked = connected
        self.error = error
        self.gate = gate
        self.calls: list[str] = []

    def connected(self) -> bool:
        return self.linked

    async def mute(self) -> None:
        self.calls.append("mute")
        if self.error is not None:
            raise self.error

    async def leave(self) -> None:
        if self.gate is not None:
            await self.gate.wait()
        self.calls.append("leave")
        if self.error is not None:
            raise self.error


def test_mute_says_after_rpc(tmp_path: Path) -> None:
    async def main() -> None:
        browser = FakeBrowser()
        stand = Stand(tmp_path, browser=browser)
        session = FakeSession()
        result = await stand.agent.mute_microphone(tool_ctx(session))
        assert browser.calls == ["mute"]
        assert session.calls == [(MICROPHONE_OFF, True, False)]
        assert result.reply_required is False
        assert json.loads(str(result.output)) == {"event": "microphone_off"}

    asyncio.run(main())


def test_mute_error_is_tool_error(tmp_path: Path) -> None:
    async def main() -> None:
        browser = FakeBrowser(error=BrowserError("страница не ответила"))
        stand = Stand(tmp_path, browser=browser)
        session = FakeSession()
        with pytest.raises(ToolError, match="страница не ответила"):
            await stand.agent.mute_microphone(tool_ctx(session))
        assert session.calls == []

    asyncio.run(main())


def test_mute_without_port(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        with pytest.raises(ToolError, match=BROWSER_UNAVAILABLE):
            await stand.agent.mute_microphone(tool_ctx(FakeSession()))

    asyncio.run(main())


def leaving(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    browser: FakeBrowser | None = None,
    session: FakeSession | None = None,
    models: FakeModels | None = None,
) -> tuple[Stand, FakeSession]:
    stand = Stand(
        tmp_path,
        browser=browser,
        models=models,
        agent_kwargs={"names": frozenset({"вока"})},
    )
    fake = session or FakeSession()
    monkeypatch.setattr(VocaAgent, "session", property(lambda self: fake))
    return stand, fake


@pytest.mark.parametrize(
    "text", ["Отключись.", "отключись", " Отключись! ", "Вока, отключись"]
)
def test_leave_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    async def main() -> None:
        browser = FakeBrowser()
        stand, session = leaving(tmp_path, monkeypatch, browser)
        with pytest.raises(StopResponse):
            await turn(stand, text)
        assert session.calls == [(LEAVING, False, False)]
        await until(lambda: browser.calls == ["leave"])

    asyncio.run(main())


@pytest.mark.parametrize(
    "text",
    [
        "Нет.",
        "Yeah.",
        "не отключайся",
        "отключись потом",
        "Всё, отключайся, на сегодня хватит",
        "пока",
    ],
)
def test_leave_not_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    async def main() -> None:
        browser = FakeBrowser()
        stand, session = leaving(tmp_path, monkeypatch, browser)
        await turn(stand, text)
        await settle()
        assert browser.calls == []
        assert LEAVING not in [said for said, _, _ in session.calls]

    asyncio.run(main())


def test_leave_waits_for_playout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        browser = FakeBrowser()
        gate = asyncio.Event()
        stand, _ = leaving(tmp_path, monkeypatch, browser, FakeSession(gates=[gate]))
        with pytest.raises(StopResponse):
            await turn(stand, "Отключись")
        for _ in range(50):
            await asyncio.sleep(0)
        assert browser.calls == []
        gate.set()
        await until(lambda: browser.calls == ["leave"])

    asyncio.run(main())


def test_leave_not_linked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        browser = FakeBrowser(connected=False)
        stand, session = leaving(tmp_path, monkeypatch, browser)
        with pytest.raises(StopResponse):
            await turn(stand, "Отключись")
        assert session.calls == [(LEAVE_FAILED, True, False)]
        assert browser.calls == []

    asyncio.run(main())


def test_leave_without_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        stand, session = leaving(tmp_path, monkeypatch)
        with pytest.raises(StopResponse):
            await turn(stand, "Отключись")
        assert session.calls == [(LEAVE_FAILED, True, False)]

    asyncio.run(main())


def test_leave_error_says_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        browser = FakeBrowser(error=BrowserError("страница не ответила"))
        stand, session = leaving(tmp_path, monkeypatch, browser)
        with pytest.raises(StopResponse):
            await turn(stand, "Отключись")
        await until(lambda: (LEAVE_FAILED, True, False) in session.calls)
        assert session.calls == [(LEAVING, False, False), (LEAVE_FAILED, True, False)]

    asyncio.run(main())


def test_leave_before_asleep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        browser = FakeBrowser()
        models = FakeModels(llm=False)
        stand, session = leaving(tmp_path, monkeypatch, browser, models=models)
        with pytest.raises(StopResponse):
            await turn(stand, "Отключись")
        await until(lambda: browser.calls == ["leave"])
        assert session.calls == [(LEAVING, False, False)]
        assert models.calls == []

    asyncio.run(main())
