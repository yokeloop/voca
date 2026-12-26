import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any, Literal

import pytest

from voca.delegation.danger import Danger
from voca.delegation.events import Event, EventState, arrival
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import (
    ApprovalNotActive,
    NotSteerable,
    OutcomeUnknown,
    Rejected,
    RunNotFound,
    RunState,
    Step,
    TaskNotFound,
    TaskNotOpen,
    Unavailable,
)
from voca.delegation.service import NO_ANSWER, POLL_S, DelegationService
from voca.delegation.sse import STEPS_KEPT

APPROVAL = {
    "description": "d",
    "command": "rm -r x",
    "choices": ["once", "deny"],
    "request_id": "r1",
}
AUTHORITY_APPROVAL = {**APPROVAL, "request_id": "p1", "execution_generation": 3}


class FakeRepo:
    def __init__(self) -> None:
        self.tasks: dict[str, Task] = {}
        self.events: dict[tuple[str, str, str], Event] = {}
        self.steps: dict[str, dict[int, Step]] = {}

    async def insert(self, task: Task) -> tuple[Task, bool]:
        if task.tool_call_id in self.tasks:
            return self.tasks[task.tool_call_id], False
        self.tasks[task.tool_call_id] = task
        return task, True

    async def save(self, task: Task, at: float, event: Event | None = None) -> None:
        self.tasks[task.tool_call_id] = task
        if event is not None:
            key = (event.tool_call_id, event.kind.value, event.request_id)
            if key not in self.events:
                self.events[key] = replace(event, id=len(self.events) + 1)

    async def get(self, key: str) -> Task | None:
        return self.tasks.get(key)

    async def list_open(self) -> list[Task]:
        found = [task for task in self.tasks.values() if task.is_open]
        return sorted(found, key=lambda task: task.created_at)

    async def list_undelivered(self) -> list[Task]:
        found = [
            task
            for task in self.tasks.values()
            if not task.is_open and task.delivered_at is None
        ]
        return sorted(found, key=lambda task: task.created_at)

    async def list_all(self) -> list[Task]:
        return sorted(self.tasks.values(), key=lambda task: -task.created_at)

    async def list_events(self, open_only: bool) -> list[Event]:
        found = [
            event
            for event in self.events.values()
            if not open_only or event.state != EventState.CLOSED
        ]
        return sorted(found, key=lambda event: (event.created_at, event.id or 0))

    async def close_request(
        self, tool_call_id: str, request_id: str, reason: str, at: float
    ) -> None:
        key = (tool_call_id, "approval", request_id)
        event = self.events.get(key)
        if event is not None and (
            event.state != EventState.CLOSED or event.closed_reason == "resolved"
        ):
            self.events[key] = replace(
                event, state=EventState.CLOSED, closed_reason=reason, updated_at=at
            )

    async def add_step(self, key: str, step: Step) -> None:
        steps = self.steps.setdefault(key, {})
        steps.setdefault(step.seq, step)
        for seq in sorted(steps)[:-STEPS_KEPT]:
            del steps[seq]

    async def list_steps(self, key: str) -> list[Step]:
        steps = self.steps.get(key, {})
        return [steps[seq] for seq in sorted(steps)]


def take(queue: list[Any]) -> Any:
    item = queue.pop(0) if len(queue) > 1 else queue[0]
    if isinstance(item, Exception):
        raise item
    return item


class FakeBackend:
    def __init__(self) -> None:
        self.created: list[Any] = []
        self.runs: dict[str, list[Any]] = {}
        self.stops: list[Any] = [None]
        self.approvals: list[Any] = [None]
        self.posts: list[tuple[str, str]] = []
        self.gets: list[tuple[str, str | None]] = []
        self.stopped: list[tuple[str, str]] = []
        self.approved: list[tuple[str, str, dict[str, Any]]] = []
        self.resolved: list[tuple[str, dict[str, Any]]] = []
        self.steers: list[tuple[str, str]] = []
        self.steer_error: Exception | None = None
        self.clarified: list[tuple[str, str, str]] = []
        self.clarify_error: Exception | None = None
        self.streams: dict[str, list[Any]] = {}
        self.follows: list[tuple[str, int | None]] = []

    async def create_run(self, key: str, text: str) -> str:
        self.posts.append((key, text))
        run_id: str = take(self.created)
        return run_id

    async def get_run(self, run_id: str, stop_reason: str | None) -> RunState:
        self.gets.append((run_id, stop_reason))
        state: RunState = take(self.runs[run_id])
        return state

    async def stop(self, run_id: str, reason: str) -> RunState | None:
        self.stopped.append((run_id, reason))
        state: RunState | None = take(self.stops)
        return state

    async def approve(
        self, run_id: str, choice: Literal["once", "deny"], approval: dict[str, Any]
    ) -> None:
        self.approved.append((run_id, choice, approval))
        take(self.approvals)

    async def resolve_unknown(self, run_id: str, admission: dict[str, Any]) -> None:
        self.resolved.append((run_id, admission))

    async def steer(self, run_id: str, text: str) -> None:
        self.steers.append((run_id, text))
        if self.steer_error is not None:
            raise self.steer_error

    async def clarify(self, run_id: str, question: dict[str, Any], answer: str) -> None:
        self.clarified.append((run_id, question["request_id"], answer))
        if self.clarify_error is not None:
            raise self.clarify_error

    async def events(
        self, run_id: str, last_seq: int | None
    ) -> AsyncIterator[dict[str, Any]]:
        self.follows.append((run_id, last_seq))
        streams = self.streams.get(run_id)
        if not streams:
            raise RunNotFound(run_id)
        stream = streams.pop(0)
        if isinstance(stream, Exception):
            raise stream
        for event in stream:
            yield event

    async def aclose(self) -> None:
        pass


class FakeClock:
    def __init__(self) -> None:
        self.now: float = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def state(run_id: str, status: TaskStatus, **fields: Any) -> RunState:
    return RunState(run_id, status, **fields)


def make(
    run_timeout: float = 900,
    answer_timeout: float = 300,
) -> tuple[DelegationService, FakeRepo, FakeBackend, FakeClock, list[Task]]:
    repo = FakeRepo()
    backend = FakeBackend()
    clock = FakeClock()
    seen: list[Task] = []
    service = DelegationService(
        repo,
        backend,
        run_timeout=run_timeout,
        answer_timeout=answer_timeout,
        clock=clock,
        sleep=clock.sleep,
        on_change=seen.append,
    )
    return service, repo, backend, clock, seen


def test_delegate_runs_to_success() -> None:
    service, repo, backend, _, seen = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.SUCCEEDED, result="готово"),
    ]

    async def main() -> Task:
        task = await service.delegate("k", "сделай")
        assert task.status == TaskStatus.RUNNING
        assert task.run_id == "run_1"
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert task.result == "готово"
    assert repo.tasks["k"] == task
    assert [item.status for item in seen] == ["queued", "running", "succeeded"]
    assert backend.posts == [("k", "сделай")]


def test_repeated_key_one_task_one_post() -> None:
    service, repo, backend, _, _ = make()
    backend.created = ["run_1"]

    async def main() -> tuple[Task, Task]:
        return await service.delegate("k", "a"), await service.delegate("k", "b")

    first, second = asyncio.run(main())
    assert first == second
    assert list(repo.tasks) == ["k"]
    assert backend.posts == [("k", "a")]


def test_rejected_post_fails_unavailable() -> None:
    service, repo, backend, _, _ = make()
    backend.created = [Rejected("429 rate_limit_exceeded")]
    with pytest.raises(Unavailable, match="rate_limit_exceeded"):
        asyncio.run(service.delegate("k", "a"))
    assert repo.tasks["k"].status == TaskStatus.FAILED
    assert repo.tasks["k"].error == "unavailable"
    assert len(backend.posts) == 1


def test_rejected_post_records_failure_event() -> None:
    service, repo, backend, _, _ = make()
    backend.created = [Rejected("429 rate_limit_exceeded")]
    with pytest.raises(Unavailable):
        asyncio.run(service.delegate("k", "a"))
    assert repo.events[("k", "failure", "")].state == EventState.ARRIVED


def test_unknown_outcome_retries_once() -> None:
    service, repo, backend, _, _ = make()
    backend.created = [OutcomeUnknown("502"), "run_1"]
    task = asyncio.run(service.delegate("k", "a"))
    assert task.status == TaskStatus.RUNNING
    assert task.run_id == "run_1"
    assert backend.posts == [("k", "a"), ("k", "a")]

    service, repo, backend, _, _ = make()
    backend.created = [OutcomeUnknown("502"), OutcomeUnknown("504")]
    with pytest.raises(Unavailable):
        asyncio.run(service.delegate("k", "a"))
    assert repo.tasks["k"].status == TaskStatus.QUEUED
    assert repo.tasks["k"].error == "unavailable"
    assert backend.posts == [("k", "a"), ("k", "a")]


def test_waiting_approval_round_trip() -> None:
    service, repo, backend, clock, seen = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]
    asked: list[float] = []

    def on_change(task: Task) -> None:
        seen.append(task)
        if task.status == TaskStatus.WAITING_APPROVAL:
            asked.append(clock.now)

    service.on_change = on_change

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    request = repo.events[("k", "approval", "r1")]
    assert request.danger == Danger.HIGH
    assert request.created_at == asked[0]
    assert repo.events[("k", "result", "")].state == EventState.ARRIVED
    assert task.status == TaskStatus.SUCCEEDED
    assert task.approval is None
    waiting = [item for item in seen if item.status == TaskStatus.WAITING_APPROVAL]
    assert len(waiting) == 1
    assert waiting[0].approval == APPROVAL
    assert [item.status for item in seen] == [
        "queued",
        "running",
        "waiting_approval",
        "running",
        "succeeded",
    ]


def test_approval_danger_from_table() -> None:
    service, repo, backend, _, _ = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        state(
            "run_1",
            TaskStatus.WAITING_APPROVAL,
            approval={**APPROVAL, "description": "package manager uninstall"},
        ),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    asyncio.run(main())
    assert repo.events[("k", "approval", "r1")].danger == Danger.MEDIUM


def test_deadline_stops_and_times_out() -> None:
    service, _repo, backend, clock, _ = make(run_timeout=10)
    backend.created = ["run_1"]
    backend.runs["run_1"] = [state("run_1", TaskStatus.RUNNING)]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert backend.stopped == [("run_1", "timeout")]
    assert task.stop_requested_at is not None
    assert task.stop_requested_at > 10
    assert task.status == TaskStatus.FAILED
    assert task.error == "timeout"
    assert clock.now - task.stop_requested_at <= 30
    assert ("run_1", "timeout") in backend.gets


def test_deadline_completed_in_stop_response() -> None:
    service, _repo, backend, _, _ = make(run_timeout=10)
    backend.created = ["run_1"]
    backend.runs["run_1"] = [state("run_1", TaskStatus.RUNNING)]
    backend.stops = [state("run_1", TaskStatus.SUCCEEDED, result="успел")]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert task.result == "успел"
    assert task.stop_requested_at is not None
    assert backend.stopped == [("run_1", "timeout")]


def test_deadline_completed_within_window() -> None:
    service, _repo, backend, clock, _ = make(run_timeout=10)
    backend.created = ["run_1"]
    backend.runs["run_1"] = [state("run_1", TaskStatus.RUNNING)]

    async def main() -> Task:
        await service.delegate("k", "a")
        backend.stops = [None]
        while clock.now <= 10:
            await clock.sleep(2)
        backend.runs["run_1"] = [
            state("run_1", TaskStatus.RUNNING),
            state("run_1", TaskStatus.SUCCEEDED, result="в окне"),
        ]
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert task.result == "в окне"
    assert backend.stopped == [("run_1", "timeout")]


def test_run_not_found_is_lost() -> None:
    service, _repo, backend, _, _ = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [RunNotFound("404")]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.FAILED
    assert task.error == "lost"


def test_unknown_calls_resolve() -> None:
    service, _repo, backend, _, seen = make()
    admission = {"admission_id": "a1", "execution_generation": 3}
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.UNKNOWN, admission=admission),
        state("run_1", TaskStatus.FAILED, error="interrupted"),
    ]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert backend.resolved == [("run_1", admission)]
    assert [item.status for item in seen] == ["queued", "running", "unknown", "failed"]
    assert task.status == TaskStatus.FAILED
    assert task.error == "interrupted"


def waiting_task(repo: FakeRepo, approval: dict[str, Any] = APPROVAL) -> None:
    repo.tasks["k"] = Task(
        "k",
        "a",
        TaskStatus.WAITING_APPROVAL,
        created_at=0,
        run_id="run_1",
        approval=approval,
    )


def test_approve_once_and_deny() -> None:
    service, repo, backend, _, _ = make()
    waiting_task(repo)

    async def main() -> None:
        await service.approve("k", "once")
        await service.approve("k", "deny")

    asyncio.run(main())
    assert backend.approved == [
        ("run_1", "once", APPROVAL),
        ("run_1", "deny", APPROVAL),
    ]
    assert repo.tasks["k"].status == TaskStatus.WAITING_APPROVAL


def test_deny_closes_request_denied() -> None:
    key = ("k", "approval", "r1")
    for choice, state, reason in (
        ("deny", EventState.CLOSED, "denied"),
        ("once", EventState.ARRIVED, None),
    ):
        service, repo, _, _, _ = make()
        waiting_task(repo)
        event = arrival(repo.tasks["k"], 0.0)
        assert event is not None
        repo.events[key] = replace(event, id=1)
        asyncio.run(service.approve("k", choice))
        assert (repo.events[key].state, repo.events[key].closed_reason) == (
            state,
            reason,
        )


def test_approve_authority_passes_generation() -> None:
    service, repo, backend, _, _ = make()
    waiting_task(repo, AUTHORITY_APPROVAL)
    asyncio.run(service.approve("k", "once"))
    assert backend.approved == [("run_1", "once", AUTHORITY_APPROVAL)]


def test_approve_conflict() -> None:
    service, repo, backend, _, _ = make()
    waiting_task(repo)
    backend.approvals = [ApprovalNotActive("409 approval_not_pending")]
    with pytest.raises(ApprovalNotActive):
        asyncio.run(service.approve("k", "once"))
    assert len(backend.approved) == 1
    repo.tasks["k"] = replace(repo.tasks["k"], status=TaskStatus.RUNNING)
    with pytest.raises(ApprovalNotActive):
        asyncio.run(service.approve("k", "once"))
    assert len(backend.approved) == 1
    with pytest.raises(TaskNotFound):
        asyncio.run(service.approve("missing", "once"))


def test_approve_expected() -> None:
    service, repo, backend, _, _ = make()
    waiting_task(repo)
    with pytest.raises(ApprovalNotActive):
        asyncio.run(
            service.approve("k", "once", expected={**APPROVAL, "request_id": "other"})
        )
    assert backend.approved == []
    asyncio.run(service.approve("k", "once", expected=APPROVAL))
    assert backend.approved == [("run_1", "once", APPROVAL)]


def test_delegate_sends_input() -> None:
    service, repo, backend, _, _ = make()
    backend.created = ["run_1"]
    task = asyncio.run(service.delegate("k", "слова", "слова и контекст"))
    assert backend.posts == [("k", "слова и контекст")]
    assert task.text == "слова"
    assert task.input == "слова и контекст"
    assert repo.tasks["k"].input == "слова и контекст"


def test_unknown_outcome_retry_sends_same_input() -> None:
    service, _, backend, _, _ = make()
    backend.created = [OutcomeUnknown("502"), "run_1"]
    asyncio.run(service.delegate("k", "слова", "слова и контекст"))
    assert backend.posts == [("k", "слова и контекст"), ("k", "слова и контекст")]


def test_recover_launch_sends_input() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task(
        "k", "слова", TaskStatus.QUEUED, created_at=0, input="слова и контекст"
    )
    backend.created = ["run_1"]
    backend.runs["run_1"] = [state("run_1", TaskStatus.SUCCEEDED, result="ok")]
    asyncio.run(service.recover())
    assert backend.posts == [("k", "слова и контекст")]


def test_recover_relaunch_refused_sends_input() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task(
        "k",
        "слова",
        TaskStatus.QUEUED,
        created_at=0,
        error="unavailable",
        input="слова и контекст",
    )
    backend.created = ["run_9"]
    asyncio.run(service.recover())
    assert backend.posts == [("k", "слова и контекст")]


def test_recover_queued() -> None:
    service, repo, backend, clock, _ = make(run_timeout=100)
    clock.now = 150
    repo.tasks["fresh"] = Task("fresh", "a", TaskStatus.QUEUED, created_at=100)
    repo.tasks["old"] = Task("old", "b", TaskStatus.QUEUED, created_at=10)
    backend.created = ["run_1"]
    backend.runs["run_1"] = [state("run_1", TaskStatus.SUCCEEDED, result="ok")]
    undelivered = asyncio.run(service.recover())
    assert backend.posts == [("fresh", "a")]
    assert repo.tasks["fresh"].status == TaskStatus.SUCCEEDED
    assert repo.tasks["fresh"].run_id == "run_1"
    assert repo.tasks["old"].status == TaskStatus.FAILED
    assert repo.tasks["old"].error == "lost before launch"
    assert [task.tool_call_id for task in undelivered] == ["old", "fresh"]


def test_recover_queued_unavailable_stops() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task(
        "k", "a", TaskStatus.QUEUED, created_at=0, error="unavailable"
    )
    backend.created = ["run_9"]
    asyncio.run(service.recover())
    assert backend.posts == [("k", "a")]
    assert backend.stopped == [("run_9", "timeout")]
    task = repo.tasks["k"]
    assert task.status == TaskStatus.FAILED
    assert task.error == "unavailable"
    assert task.run_id == "run_9"


def test_recover_running_and_waiting() -> None:
    service, repo, backend, clock, _ = make(run_timeout=100)
    clock.now = 150
    repo.tasks["r"] = Task("r", "a", TaskStatus.RUNNING, created_at=140, run_id="run_r")
    repo.tasks["w"] = Task(
        "w",
        "b",
        TaskStatus.WAITING_APPROVAL,
        created_at=145,
        run_id="run_w",
        approval=APPROVAL,
    )
    repo.tasks["x"] = Task("x", "c", TaskStatus.RUNNING, created_at=0, run_id="run_x")
    backend.runs["run_r"] = [
        state("run_r", TaskStatus.RUNNING),
        state("run_r", TaskStatus.SUCCEEDED, result="r"),
    ]
    backend.runs["run_w"] = [
        state("run_w", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        state("run_w", TaskStatus.SUCCEEDED, result="w"),
    ]
    backend.runs["run_x"] = [state("run_x", TaskStatus.RUNNING)]
    backend.stops = [state("run_x", TaskStatus.FAILED, error="timeout")]
    asyncio.run(service.recover())
    assert repo.tasks["r"].status == TaskStatus.SUCCEEDED
    assert repo.tasks["w"].status == TaskStatus.SUCCEEDED
    assert repo.tasks["w"].approval is None
    assert backend.stopped == [("run_x", "timeout")]
    assert ("run_x", None) not in backend.gets
    assert repo.tasks["x"].status == TaskStatus.FAILED
    assert repo.tasks["x"].error == "timeout"


def test_recover_returns_undelivered() -> None:
    service, repo, _backend, clock, _ = make()
    clock.now = 100
    repo.tasks["b"] = Task("b", "b", TaskStatus.FAILED, created_at=2, error="lost")
    repo.tasks["a"] = Task("a", "a", TaskStatus.SUCCEEDED, created_at=1, result="ok")
    repo.tasks["c"] = Task(
        "c", "c", TaskStatus.SUCCEEDED, created_at=3, result="ok", delivered_at=5
    )
    undelivered = asyncio.run(service.recover())
    assert [task.tool_call_id for task in undelivered] == ["a", "b"]
    task = asyncio.run(service.mark_delivered("a"))
    assert task.delivered_at == 100
    assert repo.tasks["a"].delivered_at == 100
    with pytest.raises(TaskNotFound):
        asyncio.run(service.mark_delivered("missing"))


def running(key: str = "k", run_id: str = "run_1") -> Task:
    return Task(key, "a", TaskStatus.RUNNING, created_at=0, run_id=run_id)


def test_cancel_running() -> None:
    service, repo, backend, clock, _ = make()
    clock.now = 5
    repo.tasks["k"] = running()
    backend.stops = [state("run_1", TaskStatus.FAILED, error="cancelled")]
    task = asyncio.run(service.cancel("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert task.stop_reason == "user"
    assert task.stop_requested_at == 5
    assert task.delivered_at is not None
    assert repo.tasks["k"] == task
    assert backend.stopped == [("run_1", "user")]


def test_cancel_waits_for_terminal() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = running()
    backend.stops = [None]
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.FAILED, error="cancelled"),
    ]
    task = asyncio.run(service.cancel("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert backend.gets == [("run_1", "user"), ("run_1", "user")]


def test_cancel_queued_without_run() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.QUEUED, created_at=0)
    task = asyncio.run(service.cancel("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert task.stop_reason == "user"
    assert task.delivered_at is not None
    assert backend.stopped == []


def test_cancel_queued_event_closed() -> None:
    service, repo, _, _, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.QUEUED, created_at=0)
    asyncio.run(service.cancel("k"))
    event = repo.events[("k", "failure", "")]
    assert event.state == EventState.CLOSED
    assert event.closed_reason == "cancelled"


def test_cancel_closed_raises() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.SUCCEEDED, created_at=0, result="ok")
    with pytest.raises(TaskNotOpen):
        asyncio.run(service.cancel("k"))
    assert backend.stopped == []


def test_apply_keeps_user_cancel() -> None:
    service, repo, _, _, seen = make()
    old = running()
    current = replace(old, stop_requested_at=1.0, stop_reason="user")
    repo.tasks["k"] = current
    gone = state("run_1", TaskStatus.FAILED, error="interrupted by gateway restart")
    task = asyncio.run(service._apply(old, gone))
    assert task == current
    assert repo.tasks["k"] == current
    assert seen == []


def test_apply_keeps_terminal() -> None:
    service, repo, _, _, seen = make()
    old = running()
    current = old.transition(TaskStatus.FAILED, error="cancelled")
    repo.tasks["k"] = current
    task = asyncio.run(service._apply(old, state("run_1", TaskStatus.RUNNING)))
    assert task == current
    assert repo.tasks["k"] == current
    assert seen == []


def test_expire_sets_timeout_reason() -> None:
    service, repo, backend, _, _ = make(run_timeout=10)
    repo.tasks["k"] = running()
    backend.stops = [state("run_1", TaskStatus.FAILED, error="timeout")]
    task = asyncio.run(service._expire(repo.tasks["k"]))
    assert task.stop_reason == "timeout"
    assert repo.tasks["k"].stop_reason == "timeout"


def test_steer_running() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = running()
    assert asyncio.run(service.steer("k", "добавь b.txt")) is None
    assert backend.steers == [("run_1", "добавь b.txt")]
    assert repo.tasks["k"] == running()


def test_steer_not_running_raises() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = replace(
        running(), status=TaskStatus.WAITING_APPROVAL, approval=APPROVAL
    )
    with pytest.raises(NotSteerable):
        asyncio.run(service.steer("k", "добавь b.txt"))
    assert backend.steers == []


def test_watch_settles_user_cancel() -> None:
    service, repo, backend, _, seen = make()
    repo.tasks["k"] = replace(running(), stop_requested_at=0.0, stop_reason="user")
    backend.runs["run_1"] = [state("run_1", TaskStatus.FAILED, error="cancelled")]
    task = asyncio.run(service.watch("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert task.delivered_at is not None
    assert backend.gets == [("run_1", "user")]
    assert [item.delivered_at is not None for item in seen] == [True]


def test_watch_does_not_expire_user_cancel() -> None:
    service, repo, backend, clock, _ = make(run_timeout=10)
    clock.now = 100
    repo.tasks["k"] = replace(running(), stop_requested_at=99.0, stop_reason="user")
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.FAILED, error="cancelled"),
    ]
    task = asyncio.run(service.watch("k"))
    assert backend.stopped == []
    assert task.stop_reason == "user"
    assert task.error == "cancelled"


def test_watch_closes_stuck_user_cancel() -> None:
    service, repo, backend, clock, _ = make()
    repo.tasks["k"] = replace(running(), stop_requested_at=0.0, stop_reason="user")
    backend.runs["run_1"] = [state("run_1", TaskStatus.RUNNING)]
    task = asyncio.run(service.watch("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert task.delivered_at is not None
    assert clock.now <= 34
    assert backend.stopped == []


def test_cancel_after_watch_settled() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = running()

    async def stop(run_id: str, reason: str) -> RunState | None:
        backend.stopped.append((run_id, reason))
        current = repo.tasks["k"]
        repo.tasks["k"] = current.transition(
            TaskStatus.FAILED, error="cancelled", delivered_at=1.0
        )
        return state("run_1", TaskStatus.FAILED, error="cancelled")

    backend.stop = stop  # type: ignore[method-assign]
    task = asyncio.run(service.cancel("k"))
    assert task.status == TaskStatus.FAILED
    assert task.error == "cancelled"
    assert task.delivered_at == 1.0


def test_watch_ignores_stopping_of_cancelled_request() -> None:
    service, repo, backend, _, seen = make()
    waiting_task = replace(
        running(),
        status=TaskStatus.WAITING_APPROVAL,
        approval=APPROVAL,
        stop_requested_at=0.0,
        stop_reason="user",
    )
    repo.tasks["k"] = waiting_task
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.FAILED, error="cancelled"),
    ]
    task = asyncio.run(service.watch("k"))
    assert [item.status for item in seen] == ["failed"]
    assert task.error == "cancelled"
    assert task.delivered_at is not None


def test_watch_ignores_request_of_cancelled_task() -> None:
    service, repo, backend, _, seen = make()
    repo.tasks["k"] = replace(running(), stop_requested_at=0.0, stop_reason="user")
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        state("run_1", TaskStatus.FAILED, error="cancelled"),
    ]
    task = asyncio.run(service.watch("k"))
    assert [item.status for item in seen] == ["failed"]
    assert task.approval is None
    assert task.delivered_at is not None


def test_follow_stores_steps_and_reconnects() -> None:
    service, repo, backend, clock, seen = make()
    task = Task("k", "a", TaskStatus.RUNNING, created_at=0, run_id="run_1")
    repo.tasks["k"] = task
    backend.streams["run_1"] = [
        [
            {"event": "tool.started", "seq": 0, "tool": "terminal", "timestamp": 1.0},
            {"event": "message.delta", "seq": 1, "delta": "x"},
        ],
        OutcomeUnknown("x"),
        [{"event": "tool.completed", "seq": 2, "tool": "terminal", "preview": "ok"}],
    ]
    asyncio.run(service.follow("k"))
    assert backend.follows == [
        ("run_1", None),
        ("run_1", 1),
        ("run_1", 1),
        ("run_1", 2),
    ]
    assert clock.now == 3 * POLL_S
    assert [step.seq for step in asyncio.run(repo.list_steps("k"))] == [0, 2]
    assert seen == []
    assert repo.tasks["k"] == task


def test_follow_starts_from_saved_steps() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.RUNNING, created_at=0, run_id="run_1")
    asyncio.run(
        repo.add_step("k", Step(7, "tool.started", "terminal", "ls", None, 1.0))
    )
    asyncio.run(service.follow("k"))
    assert backend.follows == [("run_1", 7)]


def test_follow_skips_replay_truncated() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.RUNNING, created_at=0, run_id="run_1")
    backend.streams["run_1"] = [
        [{"event": "replay.truncated", "oldest_seq": 3}],
        [{"event": "tool.started", "seq": 3, "tool": "terminal"}],
    ]
    asyncio.run(service.follow("k"))
    assert backend.follows == [("run_1", None), ("run_1", None), ("run_1", 3)]
    assert [step.seq for step in asyncio.run(repo.list_steps("k"))] == [3]


def test_follow_stops_on_closed_task() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = Task(
        "k", "a", TaskStatus.SUCCEEDED, created_at=0, run_id="run_1", result="ok"
    )
    backend.streams["run_1"] = [[{"event": "tool.started", "seq": 0}]]
    asyncio.run(service.follow("k"))
    assert backend.follows == []

    service, repo, backend, clock, _ = make()
    running = Task("k", "a", TaskStatus.RUNNING, created_at=0, run_id="run_1")
    repo.tasks["k"] = running
    backend.streams["run_1"] = [[{"event": "tool.started", "seq": 0}], []]

    async def close(seconds: float) -> None:
        clock.now += seconds
        repo.tasks["k"] = running.transition(TaskStatus.SUCCEEDED, result="ok")

    service.sleep = close
    asyncio.run(service.follow("k"))
    assert backend.follows == [("run_1", None)]
    assert clock.now == POLL_S


def test_follow_stops_on_not_found() -> None:
    service, repo, backend, clock, _ = make()
    repo.tasks["k"] = Task("k", "a", TaskStatus.RUNNING, created_at=0, run_id="run_1")
    asyncio.run(service.follow("k"))
    assert backend.follows == [("run_1", None)]
    assert clock.now == 0


def test_recover_starts_follow() -> None:
    service, repo, backend, clock, _ = make()
    clock.now = 10
    repo.tasks["r"] = Task("r", "a", TaskStatus.RUNNING, created_at=5, run_id="run_r")
    repo.tasks["q"] = Task("q", "b", TaskStatus.QUEUED, created_at=6)
    backend.created = ["run_q"]
    backend.runs["run_r"] = [
        state("run_r", TaskStatus.RUNNING),
        state("run_r", TaskStatus.SUCCEEDED, result="r"),
    ]
    backend.runs["run_q"] = [
        state("run_q", TaskStatus.RUNNING),
        state("run_q", TaskStatus.SUCCEEDED, result="q"),
    ]

    async def sleep(seconds: float) -> None:
        clock.now += seconds
        await asyncio.sleep(0)

    service.sleep = sleep
    asyncio.run(service.recover())
    assert ("run_r", None) in backend.follows
    assert ("run_q", None) in backend.follows
    assert repo.tasks["r"].status == TaskStatus.SUCCEEDED
    assert repo.tasks["q"].status == TaskStatus.SUCCEEDED


def question(request_id: str) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "execution_generation": 1,
        "question": "Какой цвет выбрать?",
        "choices": ["красный", "синий"],
        "multi_select": False,
    }


def asking(request_id: str) -> RunState:
    return state("run_1", TaskStatus.WAITING_ANSWER, question=question(request_id))


def test_watch_approval_question_and_back() -> None:
    service, repo, backend, _, seen = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        state("run_1", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        asking("p1"),
        state("run_1", TaskStatus.WAITING_APPROVAL, approval=APPROVAL),
        asking("p1"),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert [item.status for item in seen] == [
        "queued",
        "running",
        "waiting_approval",
        "waiting_answer",
        "waiting_approval",
        "waiting_answer",
        "succeeded",
    ]
    for item in seen:
        if item.status == TaskStatus.WAITING_APPROVAL:
            assert item.question is None
        if item.status == TaskStatus.WAITING_ANSWER:
            assert item.approval is None
    questions = [key for key in repo.events if key[1] == "question"]
    assert questions == [("k", "question", "p1")]
    assert repo.events[questions[0]].state == EventState.ARRIVED


def test_watch_second_question_same_status() -> None:
    service, repo, backend, _, seen = make()
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        asking("p1"),
        asking("p1"),
        asking("p2"),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    asyncio.run(main())
    waiting = [item for item in seen if item.status == TaskStatus.WAITING_ANSWER]
    assert [(item.question or {}).get("request_id") for item in waiting] == ["p1", "p2"]
    assert [(item.question or {}).get("asked_at") for item in waiting] == [
        0,
        2 * POLL_S,
    ]
    assert [key for key in repo.events if key[1] == "question"] == [
        ("k", "question", "p1"),
        ("k", "question", "p2"),
    ]


def test_answer_timeout_sends_no_answer() -> None:
    service, _, backend, clock, _ = make(answer_timeout=5)
    backend.created = ["run_1"]
    backend.runs["run_1"] = [
        asking("p1"),
        asking("p1"),
        asking("p1"),
        asking("p1"),
        state("run_1", TaskStatus.RUNNING),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]
    sent: list[float] = []
    clarify = backend.clarify

    async def recording(run_id: str, asked: dict[str, Any], answer: str) -> None:
        sent.append(clock.now)
        await clarify(run_id, asked, answer)

    backend.clarify = recording  # type: ignore[method-assign]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert backend.clarified == [("run_1", "p1", NO_ANSWER)]
    assert sent == [3 * POLL_S]


def test_answer_timeout_retries_after_error() -> None:
    service, _, backend, _, _ = make(answer_timeout=5)
    backend.created = ["run_1"]
    backend.clarify_error = OutcomeUnknown("x")
    backend.runs["run_1"] = [
        asking("p1"),
        asking("p1"),
        asking("p1"),
        asking("p1"),
        asking("p1"),
        state("run_1", TaskStatus.SUCCEEDED, result="ok"),
    ]

    async def main() -> Task:
        await service.delegate("k", "a")
        return await service.watch("k")

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert backend.clarified == [("run_1", "p1", NO_ANSWER)] * 2


def waiting_answer() -> Task:
    return replace(
        running(),
        status=TaskStatus.WAITING_ANSWER,
        question={**question("p1"), "asked_at": 0.0},
    )


def test_steer_waiting_answer_clarifies() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = waiting_answer()
    answered = asyncio.run(service.steer("k", "синий"))
    assert answered == waiting_answer().question
    assert backend.clarified == [("run_1", "p1", "синий")]
    assert backend.steers == []
    assert repo.tasks["k"] == waiting_answer()


def test_steer_answer_conflict() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = waiting_answer()
    backend.clarify_error = NotSteerable("409")
    with pytest.raises(NotSteerable):
        asyncio.run(service.steer("k", "синий"))
    assert repo.tasks["k"] == waiting_answer()


def test_steer_running_only_never_clarifies() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = running()
    asyncio.run(service.steer_running("k", "добавь b.txt"))
    assert backend.steers == [("run_1", "добавь b.txt")]
    repo.tasks["k"] = waiting_answer()
    with pytest.raises(NotSteerable):
        asyncio.run(service.steer_running("k", "синий"))
    assert backend.clarified == []
    assert backend.steers == [("run_1", "добавь b.txt")]


def test_steer_refuses_other_question() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = waiting_answer()
    with pytest.raises(NotSteerable):
        asyncio.run(service.steer("k", "синий", "p0"))
    assert backend.clarified == []
    assert asyncio.run(service.steer("k", "синий", "p1")) == waiting_answer().question
    assert backend.clarified == [("run_1", "p1", "синий")]


def test_steer_with_question_refuses_running() -> None:
    service, repo, backend, _, _ = make()
    repo.tasks["k"] = running()
    with pytest.raises(NotSteerable):
        asyncio.run(service.steer("k", "синий", "p1"))
    assert backend.steers == []


def make_agents() -> tuple[DelegationService, FakeRepo, FakeBackend, FakeBackend]:
    repo = FakeRepo()
    first = FakeBackend()
    second = FakeBackend()
    clock = FakeClock()
    service = DelegationService(
        repo,
        first,
        agents={"hermes": first, "mypi": second},
        run_timeout=900,
        clock=clock,
        sleep=clock.sleep,
    )
    return service, repo, first, second


def test_delegate_routes_by_agent() -> None:
    service, repo, first, second = make_agents()
    second.created = ["run_m"]
    second.runs["run_m"] = [
        state("run_m", TaskStatus.RUNNING),
        state("run_m", TaskStatus.SUCCEEDED, result="готово"),
    ]
    second.streams["run_m"] = [[{"event": "tool.started", "seq": 1}]]

    async def main() -> Task:
        task = await service.delegate("k", "сделай", agent="mypi")
        assert task.agent == "mypi"
        _, done = await asyncio.gather(service.follow("k"), service.watch("k"))
        return done

    task = asyncio.run(main())
    assert task.status == TaskStatus.SUCCEEDED
    assert task.agent == "mypi"
    assert repo.tasks["k"].agent == "mypi"
    assert second.posts == [("k", "сделай")]
    assert [run_id for run_id, _ in second.gets] == ["run_m", "run_m"]
    assert second.follows[0] == ("run_m", None)
    assert first.posts == []
    assert first.gets == []
    assert first.follows == []


def test_recover_routes_by_agent() -> None:
    service, repo, first, second = make_agents()
    repo.tasks["r"] = Task(
        "r", "a", TaskStatus.RUNNING, created_at=0, run_id="run_r", agent="mypi"
    )
    repo.tasks["q"] = Task("q", "b", TaskStatus.QUEUED, created_at=0, agent="mypi")
    repo.tasks["h"] = Task("h", "c", TaskStatus.RUNNING, created_at=0, run_id="run_h")
    second.runs["run_r"] = [state("run_r", TaskStatus.SUCCEEDED, result="r")]
    second.created = ["run_q"]
    second.runs["run_q"] = [state("run_q", TaskStatus.SUCCEEDED, result="q")]
    first.runs["run_h"] = [state("run_h", TaskStatus.SUCCEEDED, result="h")]
    asyncio.run(service.recover())
    assert [repo.tasks[key].status for key in ("r", "q", "h")] == [
        TaskStatus.SUCCEEDED
    ] * 3
    assert second.posts == [("q", "b")]
    assert sorted(run_id for run_id, _ in second.gets) == ["run_q", "run_r"]
    assert first.posts == []
    assert [run_id for run_id, _ in first.gets] == ["run_h"]


def test_cancel_and_approve_route_by_agent() -> None:
    service, repo, first, second = make_agents()
    repo.tasks["w"] = Task(
        "w",
        "a",
        TaskStatus.WAITING_APPROVAL,
        created_at=0,
        run_id="run_w",
        approval=APPROVAL,
        agent="mypi",
    )
    repo.tasks["c"] = Task(
        "c", "b", TaskStatus.RUNNING, created_at=0, run_id="run_c", agent="mypi"
    )
    repo.tasks["s"] = Task(
        "s", "b", TaskStatus.RUNNING, created_at=0, run_id="run_s", agent="mypi"
    )
    second.stops = [state("run_c", TaskStatus.FAILED, error="cancelled")]

    async def main() -> None:
        await service.approve("w", "once")
        await service.cancel("c")
        await service.steer("s", "ещё")

    asyncio.run(main())
    assert second.approved == [("run_w", "once", APPROVAL)]
    assert second.stopped == [("run_c", "user")]
    assert second.steers == [("run_s", "ещё")]
    assert first.approved == first.stopped == first.steers == []


def test_unknown_agent_unavailable() -> None:
    service, repo, first, second = make_agents()
    with pytest.raises(Unavailable, match="agent nope"):
        asyncio.run(service.delegate("k", "a", agent="nope"))
    assert repo.tasks == {}
    assert first.posts == second.posts == []


def test_null_agent_uses_first() -> None:
    service, repo, first, second = make_agents()
    first.created = ["run_1"]
    first.runs["run_1"] = [state("run_1", TaskStatus.SUCCEEDED, result="ok")]
    first.runs["run_g"] = [state("run_g", TaskStatus.SUCCEEDED, result="g")]
    repo.tasks["g"] = Task(
        "g", "a", TaskStatus.RUNNING, created_at=0, run_id="run_g", agent="gone"
    )

    async def main() -> tuple[Task, Task]:
        await service.delegate("k", "a")
        return await service.watch("k"), await service.watch("g")

    task, gone = asyncio.run(main())
    assert task.agent is None
    assert task.status == gone.status == TaskStatus.SUCCEEDED
    assert first.posts == [("k", "a")]
    assert second.posts == second.gets == []
