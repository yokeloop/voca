import asyncio
import json
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, Self, cast

import pytest
from livekit.agents import RunContext, StopResponse, llm
from livekit.agents.voice import AgentSession
from livekit.agents.voice.events import UserStateChangedEvent

from voca.clientio.browser import Browser
from voca.clientio.cards import CardState
from voca.config import DecisionConfig
from voca.conversation.agent import (
    APPROVAL_FAILED,
    APPROVAL_GONE,
    DENIED_NOTE,
    EVENT_PROMPT,
    VocaAgent,
)
from voca.conversation.approval_stream import (
    ASK_FAILED,
    EXIT_TEXT,
    FAILED_TEXT,
    Stream,
    Thresholds,
)
from voca.conversation.compaction import Limits
from voca.conversation.instructions import InstructionLoader
from voca.conversation.summarizer import Failure, Summarizer, Summary
from voca.conversation.verdict import (
    Ask,
    DecisionFailure,
    Move,
    Sorted,
    sorter_body,
)
from voca.delegation.danger import Danger
from voca.delegation.events import Event, EventState, advance, arrival
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import (
    ApprovalNotActive,
    RunNotFound,
    RunState,
    Step,
    Unavailable,
)
from voca.delegation.service import DelegationService
from voca.delegation.sse import STEPS_KEPT
from voca.models.model import Models
from voca.telemetry.jsonl import JsonlLog

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"
NOW = 10.0
SORTER_PROMPT = DecisionConfig().sorter_prompt()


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

    async def advance_event(self, event_id: int, state: EventState, at: float) -> bool:
        for key, event in self.events.items():
            if event.id == event_id:
                try:
                    self.events[key] = advance(event, state, at)
                except ValueError:
                    return False
                return True
        return False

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

    def event(self, event_id: int) -> Event:
        return next(event for event in self.events.values() if event.id == event_id)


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


class FakeSummarizer(Summarizer):
    def __init__(
        self, result: Summary | Failure, *, ready: bool = True, hold: bool = False
    ) -> None:
        super().__init__(None, model="fake")
        self.result = result
        self.prompts: list[str] = []
        self.gate = asyncio.Event()
        self.is_ready = ready
        if not hold:
            self.gate.set()

    @property
    def ready(self) -> bool:
        return self.is_ready

    async def summarize(self, prompt: str) -> Summary | Failure:
        self.prompts.append(prompt)
        await self.gate.wait()
        return self.result


LIMITS = Limits(threshold=500, tail_budget=300, tail_turns_min=2)


def add_pairs(ctx: llm.ChatContext, first: int, count: int, start: float) -> None:
    for n in range(first, first + count):
        ctx.add_message(
            role="user", content=f"факт {n} " + "у" * 300, created_at=start + 2 * n
        )
        ctx.add_message(
            role="assistant", content="а" * 300, created_at=start + 2 * n + 1
        )


def history(count: int, start: float = 1000.0) -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    add_pairs(ctx, 1, count, start)
    ctx.items.insert(0, llm.ChatMessage(role="system", content=["Инструкции"]))
    return ctx


def opened() -> asyncio.Event:
    event = asyncio.Event()
    event.set()
    return event


REPLY = "Кстати, Hermes прислал запрос."
NOTICE = "Hermes просит разрешения."
READING = "Он хочет удалить каталог /tmp/x. Разрешить?"


class FakeHandle:
    def __init__(
        self,
        text: str,
        add_to_chat_ctx: bool,
        events: list[tuple[str, str]],
        agent: VocaAgent | None,
        interrupted: bool,
        gate: asyncio.Event,
        played: str | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.text = text
        self.played = text if played is None else played
        self.add_to_chat_ctx = add_to_chat_ctx
        self.events = events
        self.agent = agent
        self.interrupted = interrupted
        self.gate = gate
        self.error = error
        self.finished = False
        self.chat_items: list[llm.ChatItem] = []

    def exception(self) -> BaseException | None:
        return self.error

    def done(self) -> bool:
        return self.finished

    async def wait_for_playout(self) -> None:
        await self.gate.wait()
        if self.add_to_chat_ctx and self.played and self.error is None:
            if self.agent is not None:
                ctx = self.agent.chat_ctx.copy()
                self.chat_items.append(
                    ctx.add_message(role="assistant", content=self.played)
                )
                await self.agent.update_chat_ctx(ctx)
            else:
                self.chat_items.append(
                    llm.ChatMessage(role="assistant", content=[self.played])
                )
        self.finished = True
        self.events.append(("playout", self.text))


class FakeChat:
    def __init__(self, reply: str, error: Exception | None) -> None:
        self.reply = reply
        self.error = error

    async def __aenter__(self) -> Self:
        if self.error is not None:
            raise self.error
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def __aiter__(self) -> AsyncIterator[llm.ChatChunk]:
        return self.chunks()

    async def chunks(self) -> AsyncIterator[llm.ChatChunk]:
        for part in self.reply.split(" "):
            yield llm.ChatChunk(
                id="c", delta=llm.ChoiceDelta(role="assistant", content=part + " ")
            )


class FakeLLM(llm.LLM):
    def __init__(
        self, reply: str = "Пакет voca-48-none.", error: Exception | None = None
    ) -> None:
        super().__init__()
        self.reply = reply
        self.error = error
        self.seen: list[llm.ChatContext] = []

    def chat(self, *, chat_ctx: llm.ChatContext, **kwargs: Any) -> Any:
        self.seen.append(chat_ctx)
        return FakeChat(self.reply, self.error)


class FakeSession:
    def __init__(
        self,
        *,
        closing: bool = False,
        agent: VocaAgent | None = None,
        interrupts: list[bool] | None = None,
        gates: list[asyncio.Event] | None = None,
        played: list[str | None] | None = None,
        errors: list[BaseException | None] | None = None,
    ) -> None:
        self.closing = closing
        self.played = played or []
        self.errors = errors or []
        self.agent = agent
        self.interrupts = interrupts or []
        self.gates = gates or []
        self.calls: list[tuple[str, bool, bool]] = []
        self.events: list[tuple[str, str]] = []
        self.handles: list[FakeHandle] = []
        self.replies: list[tuple[str, Any, bool]] = []
        self.idles = 0
        self.llm: Any = FakeLLM()

    def say(
        self, text: str, *, allow_interruptions: bool, add_to_chat_ctx: bool
    ) -> FakeHandle:
        if self.closing:
            raise RuntimeError("closing")
        self.calls.append((text, allow_interruptions, add_to_chat_ctx))
        self.events.append(("say", text))
        gate = self.gates.pop(0) if self.gates else opened()
        interrupted = self.interrupts.pop(0) if self.interrupts else False
        played = self.played.pop(0) if self.played else None
        handle = FakeHandle(
            text, add_to_chat_ctx, self.events, self.agent, interrupted, gate, played
        )
        self.handles.append(handle)
        return handle

    def generate_reply(
        self, *, instructions: str, tool_choice: Any, allow_interruptions: bool
    ) -> FakeHandle:
        if self.closing:
            raise RuntimeError("closing")
        self.replies.append((instructions, tool_choice, allow_interruptions))
        self.events.append(("reply", instructions))
        gate = self.gates.pop(0) if self.gates else opened()
        interrupted = self.interrupts.pop(0) if self.interrupts else False
        played = self.played.pop(0) if self.played else None
        error = self.errors.pop(0) if self.errors else None
        handle = FakeHandle(
            REPLY, True, self.events, self.agent, interrupted, gate, played, error
        )
        self.handles.append(handle)
        return handle

    async def wait_for_idle(self) -> None:
        self.idles += 1


async def tick(_: float) -> None:
    await asyncio.sleep(0)


async def until(condition: Callable[[], bool]) -> None:
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def settle() -> None:
    for _ in range(50):
        await asyncio.sleep(0)


def sorted_(move: Move = "approve", confidence: float = 0.9) -> Sorted:
    return Sorted(None, 0.0, 10, move=move, move_confidence=confidence)


READ = Sorted("reply", 0.9, 10, read="read", read_confidence=0.9)
READ_TEXT = "Зачитай уведомления."


class FakeSorter:
    def __init__(
        self, script: dict[str, Sorted] | None = None, failure: str = "connection"
    ) -> None:
        self.script = script or {}
        self.failure = failure
        self.seen: list[dict[str, str]] = []
        self.asks: list[Ask] = []
        self.calls: list[bool] = []

    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure:
        self.seen.append(state)
        self.asks.append(ask)
        self.calls.append(call)
        found = self.script.get(state["фраза пользователя"])
        return found if found is not None else DecisionFailure(self.failure, 300)


class Stand:
    def __init__(
        self,
        tmp_path: Path,
        *,
        sorter: FakeSorter | None = None,
        thresholds: Thresholds | None = None,
        approval_reminder_s: float = 0.0,
        sleep: Callable[[float], Awaitable[None]] = tick,
        clock: Callable[[], float] = lambda: NOW,
        limits: Limits | None = None,
        summarizer: Summarizer | None = None,
        models: Models | None = None,
        agent_kwargs: dict[str, Any] | None = None,
        browser: Browser | None = None,
    ) -> None:
        self.sorter = sorter
        directory = tmp_path / "instructions"
        shutil.copytree(EXAMPLE, directory, dirs_exist_ok=True)
        self.loader = InstructionLoader(directory)
        self.events = tmp_path / "events.jsonl"
        self.repo = FakeRepo()
        self.backend = FakeBackend()
        self.service = DelegationService(
            self.repo, self.backend, run_timeout=900, clock=clock, sleep=sleep
        )
        self.thresholds = thresholds
        self.approval_reminder_s = approval_reminder_s
        self.limits = limits
        self.summarizer = summarizer
        self.models = models
        self.agent_kwargs = agent_kwargs
        self.browser = browser
        self.agent = self.make_agent()
        self.history = asyncio.Event()

    def make_agent(self) -> VocaAgent:
        instructions = self.loader.load()
        agent = VocaAgent(
            loader=self.loader,
            instructions=instructions,
            log=JsonlLog(self.events, session="t"),
            cards=CardState(instructions),
            ctx_high=13926,
            ctx_low=6553,
            limits=self.limits,
            summarizer=self.summarizer,
            delegation=self.service,
            sorter=self.sorter,
            sorter_prompt=SORTER_PROMPT,
            thresholds=self.thresholds,
            approval_reminder_s=self.approval_reminder_s,
            models=self.models,
            browser=self.browser,
            load_words=frozenset({"загрузи"}),
            **(self.agent_kwargs or {}),
        )
        self.service.on_change = agent.on_task_change
        return agent

    async def sent(self) -> None:
        await self.history.wait()

    def start(self, session: FakeSession, agent: VocaAgent | None = None) -> None:
        (agent or self.agent).start_delivery(
            cast(AgentSession[Any], session), self.sent
        )

    def open(self, agent: VocaAgent | None = None) -> None:
        (agent or self.agent).set_present(True)
        self.history.set()

    def all_rows(self, kind: str) -> list[dict[str, Any]]:
        found = [
            json.loads(line)
            for line in self.events.read_text(encoding="utf-8").splitlines()
        ]
        return [row for row in found if row["kind"] == kind]

    def rows(self, key: str) -> list[dict[str, object]]:
        return [row for row in self.all_rows("task") if row["tool_call_id"] == key]

    def put(self, task: Task) -> Task:
        self.repo.tasks[task.tool_call_id] = task
        return task


APPROVAL = {
    "description": "delete in root path",
    "command": "rm -r /tmp/x",
    "choices": ["once", "deny", "session", "always"],
    "request_id": "p1",
    "execution_generation": 3,
}
PACKAGE = {
    "description": "package manager uninstall",
    "command": "apt remove voca-48-none",
    "choices": ["once", "deny"],
    "request_id": "p2",
}


def waiting(
    key: str, approval: dict[str, object] = APPROVAL, created_at: float = 1.0
) -> Task:
    return Task(
        key,
        "Удали каталог /tmp/x",
        TaskStatus.WAITING_APPROVAL,
        created_at=created_at,
        run_id=f"run_{key}",
        approval=approval,
    )


def finished(key: str, result: str = "Ответ.", created_at: float = 1.0) -> Task:
    return Task(key, "t", TaskStatus.SUCCEEDED, created_at=created_at, result=result)


def asking(key: str, request_id: str = "p1", created_at: float = 1.0) -> Task:
    return Task(
        key,
        f"Поручение {key}",
        TaskStatus.WAITING_ANSWER,
        created_at=created_at,
        run_id=f"run_{key}",
        question={
            "request_id": request_id,
            "execution_generation": 1,
            "question": "Какой цвет выбрать: красный или синий?",
            "choices": ["красный", "синий"],
            "multi_select": False,
            "asked_at": created_at,
        },
    )


def said(text: str, started: float | None = None) -> llm.ChatMessage:
    if started is None:
        return llm.ChatMessage(role="user", content=[text])
    return llm.ChatMessage(
        role="user", content=[text], metrics={"started_speaking_at": started}
    )


async def request(stand: Stand, task: Task) -> Event:
    await stand.repo.save(task, NOW, arrival(task, NOW))
    stand.agent.on_task_change(task)
    return next(
        event
        for event in stand.repo.events.values()
        if event.tool_call_id == task.tool_call_id
        and event.request_id == (task.approval or {}).get("request_id")
    )


def ctx(call_id: str, handle: Any) -> RunContext[Any]:
    return cast(
        RunContext[Any],
        SimpleNamespace(
            function_call=SimpleNamespace(call_id=call_id),
            speech_handle=handle,
        ),
    )


async def say(stand: Stand, text: str) -> None:
    ctx = stand.agent.chat_ctx.copy()
    ctx.add_message(role="assistant", content=text)
    await stand.agent.update_chat_ctx(ctx)


async def turn(
    stand: Stand, text: str, answer: str | None = "Ответ агента."
) -> llm.ChatContext:
    turn_ctx = stand.agent.chat_ctx.copy()
    message = said(text)
    await stand.agent.on_user_turn_completed(turn_ctx, message)
    ctx = stand.agent.chat_ctx.copy()
    ctx.items.append(message)
    if answer is not None:
        ctx.add_message(role="assistant", content=answer)
    await stand.agent.update_chat_ctx(ctx)
    return turn_ctx


def notes(turn_ctx: llm.ChatContext) -> list[str]:
    return [
        item.text_content or ""
        for item in turn_ctx.items
        if item.type == "message" and item.role == "system"
    ]


def facts(ctx: llm.ChatContext) -> list[tuple[str, dict[str, Any]]]:
    return [
        (item.name, json.loads(item.output))
        for item in ctx.items
        if item.type == "function_call_output"
    ]


def events_of(ctx: llm.ChatContext) -> list[object]:
    return [output.get("event") for _, output in facts(ctx)]


def summaries(agent: VocaAgent) -> int:
    return sum(
        1
        for item in agent.chat_ctx.items
        if item.type == "message" and item.extra.get("voca_summary")
    )


def approvals(stand: Stand, key: str) -> list[tuple[object, object]]:
    return [
        (row["approval"], row["by"]) for row in stand.rows(key) if "approval" in row
    ]


def attach(
    monkeypatch: pytest.MonkeyPatch,
    stand: Stand,
    interrupts: list[bool] | None = None,
) -> FakeSession:
    session = FakeSession(agent=stand.agent, interrupts=interrupts)
    monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
    return session


async def play(session: FakeSession) -> None:
    for handle in session.handles:
        if not handle.finished:
            await handle.wait_for_playout()


async def stopped(stand: Stand, text: str) -> None:
    with pytest.raises(StopResponse):
        await turn(stand, text)


def spoken(session: FakeSession) -> list[str]:
    return [call[0] for call in session.calls]


def test_request_notice_said(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        await settle()
        assert session.calls == [(NOTICE, True, False)]
        assert session.replies == []
        assert facts(stand.agent.chat_ctx) == []
        assert stand.repo.event(1).state == EventState.ARRIVED
        assert stand.agent.code_said is not None
        assert stand.agent.code_said[0] == NOTICE
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_notice_counts_requests(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        await request(stand, waiting("a"))
        await request(stand, waiting("b", PACKAGE, created_at=2.0))
        await settle()
        stand.start(session)
        stand.open()
        await until(lambda: len(session.calls) == 1)
        await settle()
        assert [call[0] for call in session.calls] == [
            "Hermes просит разрешения, запросов 2."
        ]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_interrupted_notice_repeated(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent, interrupts=[True, False])
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 2)
        await settle()
        assert [call[0] for call in session.calls] == [NOTICE, NOTICE]
        assert session.replies == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_notice_once_per_request(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        task = waiting("a")
        await request(stand, task)
        await until(lambda: len(session.calls) == 1)
        stand.agent.on_task_change(task)
        await settle()
        assert len(session.calls) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_notice_and_result(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        done = finished("r")
        await stand.repo.save(done, NOW, arrival(done, NOW))
        stand.agent.enqueue(done)
        await request(stand, waiting("a"))
        await settle()
        stand.start(session)
        stand.open()
        await until(lambda: stand.repo.tasks["r"].delivered_at is not None)
        spoken = [event for event in session.events if event[0] in ("say", "reply")]
        assert [kind for kind, _ in spoken] == ["say", "reply"]
        assert spoken[0][1] == NOTICE
        assert spoken[1][1].startswith(EVENT_PROMPT)
        assert stand.repo.event(2).state == EventState.ARRIVED
        await stand.agent.stop_delegation()

    asyncio.run(main())


PACKAGE_READING = (
    "По поручению «Удали каталог /tmp/x» Hermes просит: удаление пакета. Разрешить?"
)
ROOT_READING = (
    "По поручению «Удали каталог /tmp/x» Hermes просит: "
    "удаление в корневом каталоге. Разрешить?"
)


def test_read_request_opens_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        before = [item.id for item in stand.agent.chat_ctx.items]
        await stopped(stand, READ_TEXT)
        assert session.calls == [(PACKAGE_READING, True, False)]
        assert [item.id for item in stand.agent.chat_ctx.items] == before
        assert stand.agent.stream is not None
        assert not stand.agent.stream_closed.is_set()
        assert sorter.asks == ["read"]
        assert sorter.seen[0]["последняя фраза агента"] == ""
        assert stand.all_rows("approval_stream")[0]["action"] == "open"
        await stand.agent.stop_delegation()

    asyncio.run(main())


READ_WORK = Sorted(
    "reply",
    0.9,
    10,
    read="read",
    read_confidence=0.9,
    route="work",
    route_confidence=0.9,
)
READ_LOW_WORK = replace(READ_WORK, route_confidence=0.3)
WORK_TEXT = "Поручи Hermes найти отчёт за ноябрь."


def test_read_with_work_route_goes_to_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({WORK_TEXT: READ_WORK})
        stand = Stand(tmp_path, sorter=sorter)
        stand.agent.route_threshold = 0.4
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, WORK_TEXT)
        assert stand.agent.stream is None
        assert sorter.asks == ["read"]
        assert [row["action"] for row in stand.all_rows("routed")] == ["delegated"]
        assert stand.all_rows("approval_stream") == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_read_with_low_work_opens_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({WORK_TEXT: READ_LOW_WORK})
        stand = Stand(tmp_path, sorter=sorter)
        stand.agent.route_threshold = 0.4
        attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, WORK_TEXT)
        assert stand.agent.stream is not None
        assert stand.all_rows("approval_stream")[0]["action"] == "open"
        assert stand.all_rows("routed") == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_yes_after_reading_approves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Да.": sorted_()})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        assert stand.backend.approved == [("run_a", "once", PACKAGE)]
        assert facts(stand.agent.chat_ctx) == [
            (
                "list_tasks",
                {
                    "id": "a",
                    "event": "approved",
                    "by": "voice",
                    "request": "удаление пакета",
                    "итог": "разрешён голосом",
                },
            )
        ]
        assert spoken(session)[-1] == "Разрешил. Запросов больше нет."
        assert sorter.asks == ["read", "stream"]
        assert sorter.seen[1] == {
            "последняя фраза агента": PACKAGE_READING,
            "фраза пользователя": "Да.",
        }
        assert stand.agent.stream is None
        assert stand.agent.stream_closed.is_set()
        assert [row["action"] for row in stand.all_rows("approval_stream")] == [
            "open",
            "approve",
            "close",
        ]
        assert approvals(stand, "a") == [("once", "voice")]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_yes_after_cut_reading_repeats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand, interrupts=[True])
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        assert stand.backend.approved == []
        assert spoken(session) == [PACKAGE_READING, PACKAGE_READING]
        [row] = [r for r in stand.all_rows("approval_stream") if "move" in r]
        assert (row["action"], row["read"], row["heard"]) == ("repeat", False, False)
        await play(session)
        await stopped(stand, "Да.")
        assert stand.backend.approved == [("run_a", "once", PACKAGE)]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_high_needs_second_yes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a"))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        assert stand.backend.approved == []
        assert spoken(session)[-1] == "Точно разрешить: удаление в корневом каталоге?"
        await play(session)
        await stopped(stand, "Да.")
        assert stand.backend.approved == [("run_a", "once", APPROVAL)]
        assert spoken(session) == [
            ROOT_READING,
            "Точно разрешить: удаление в корневом каталоге?",
            "Разрешил. Запросов больше нет.",
        ]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_no_denies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Нет, не надо.": sorted_("deny")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a"))
        await stopped(stand, READ_TEXT)
        await stopped(stand, "Нет, не надо.")
        assert stand.backend.approved == [("run_a", "deny", APPROVAL)]
        assert facts(stand.agent.chat_ctx)[-1][1]["note"] == DENIED_NOTE
        assert facts(stand.agent.chat_ctx)[-1][1]["event"] == "denied"
        assert facts(stand.agent.chat_ctx)[-1][1]["итог"] == "отклонён голосом"
        assert spoken(session)[-1] == "Отклонил. Запросов больше нет."
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_next_reads_following(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        sorter = FakeSorter(
            {READ_TEXT: READ, "Да.": sorted_(), "Дальше.": sorted_("next")}
        )
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await request(stand, waiting("b", created_at=2.0))
        await stopped(stand, READ_TEXT)
        assert spoken(session) == [f"Запрос 1 из 2. {PACKAGE_READING}"]
        await play(session)
        await stopped(stand, "Да.")
        assert spoken(session)[-1] == f"Разрешил. Запрос 2 из 2. {ROOT_READING}"
        await play(session)
        await stopped(stand, "Дальше.")
        assert spoken(session)[-1] == EXIT_TEXT
        assert stand.backend.approved == [("run_a", "once", PACKAGE)]
        assert stand.agent.stream is None
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_repeat_reads_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Повтори.": sorted_("repeat")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        first = stand.agent.stream_read
        await stopped(stand, "Повтори.")
        assert spoken(session) == [PACKAGE_READING, PACKAGE_READING]
        assert stand.agent.stream_read is not first
        assert stand.agent.stream_read is session.handles[-1]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_ask_answers_outside_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        question = "А что он удалит?"
        sorter = FakeSorter({READ_TEXT: READ, question: sorted_("ask")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        before = [item.id for item in stand.agent.chat_ctx.items]
        await stopped(stand, question)
        assert spoken(session)[-1] == "Пакет voca-48-none. Разрешить?"
        assert [item.id for item in stand.agent.chat_ctx.items] == before
        [ctx_] = session.llm.seen
        system, user = [item.text_content for item in ctx_.items]
        assert system is not None and system.startswith(
            "Пользователь спрашивает о запросе Hermes"
        )
        assert '"команда": "apt remove voca-48-none"' in system
        assert user == question
        assert stand.backend.approved == []
        [row] = [r for r in stand.all_rows("approval_stream") if r["action"] == "ask"]
        assert "ms" in row
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_ask_failure_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        question = "А что он удалит?"
        stand = Stand(
            tmp_path, sorter=FakeSorter({READ_TEXT: READ, question: sorted_("ask")})
        )
        session = attach(monkeypatch, stand)
        session.llm = FakeLLM(error=RuntimeError("down"))
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await stopped(stand, question)
        assert spoken(session)[-1] == f"{ASK_FAILED} Разрешить?"
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_exit_move_closes_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Давай вернёмся.": sorted_("exit")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await stopped(stand, "Давай вернёмся.")
        assert sorter.asks[-1] == "stream"
        assert spoken(session)[-1] == EXIT_TEXT
        assert stand.agent.stream is None
        assert stand.backend.approved == []
        rows = stand.all_rows("approval_stream")
        assert [row["action"] for row in rows[-2:]] == ["exit", "close"]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_next_move_skips_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Следующий.": sorted_("next")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await request(stand, waiting("b", created_at=2.0))
        await stopped(stand, READ_TEXT)
        await stopped(stand, "Следующий.")
        assert sorter.asks[-1] == "stream"
        assert spoken(session)[-1] == f"Запрос 2 из 2. {ROOT_READING}"
        assert stand.all_rows("approval_stream")[-1]["action"] == "skip"
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_other_closes_stream_and_reaches_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        weather = "Какая завтра погода?"
        sorter = FakeSorter({READ_TEXT: READ, weather: sorted_("other")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await turn(stand, weather)
        assert stand.agent.stream is None
        assert spoken(session) == [PACKAGE_READING]
        texts = [
            item.text_content
            for item in stand.agent.chat_ctx.items
            if item.type == "message" and item.role == "user"
        ]
        assert texts == [weather]
        assert sorter.asks == ["read", "stream"]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_low_confidence_unclear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Ну да.": sorted_(confidence=0.3)})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Ну да.")
        assert spoken(session)[-1] == "Не понял. Разрешить?"
        assert stand.backend.approved == []
        assert stand.agent.stream is not None
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_stream_sorter_failure_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ}))
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да, удаляй.")
        assert spoken(session)[-1] == FAILED_TEXT
        assert stand.backend.approved == []
        assert stand.agent.stream is None
        [row] = [
            r for r in stand.all_rows("approval_stream") if r["action"] == "failed"
        ]
        assert row["reason"] == "connection"
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_sorter_off_never_approves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await turn(stand, READ_TEXT)
        assert stand.agent.stream is None
        assert session.calls == []
        await stand.agent._open_stream(await stand.agent._requests())
        await play(session)
        await stopped(stand, "Да.")
        assert spoken(session)[-1] == FAILED_TEXT
        assert stand.backend.approved == []
        assert stand.repo.event(1).danger == Danger.MEDIUM
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_resumed_speech_holds_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        agent = stand.agent
        agent.quiet_at = agent.clock()
        hook = asyncio.ensure_future(stopped(stand, "Да."))
        await asyncio.sleep(0.05)
        assert not hook.done()
        agent.on_user_state(
            UserStateChangedEvent(
                old_state="listening", new_state="speaking", created_at=agent.clock()
            )
        )
        await hook
        assert stand.backend.approved == []
        assert stand.agent.stream is not None
        assert stand.all_rows("approval_stream")[-1]["action"] == "resumed"
        await agent.stop_delegation()

    asyncio.run(main())


def test_answered_by_button_closes_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        weather = "Какая завтра погода?"
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ}))
        session = attach(monkeypatch, stand)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a", PACKAGE))
        await until(lambda: len(session.calls) == 1)
        await stopped(stand, READ_TEXT)
        assert await stand.agent.approve_from_page("a", "p2", "once") == {"ok": True}
        assert stand.agent.stream is None
        await until(lambda: spoken(session)[-1] == "Разрешил.")
        await turn(stand, weather)
        assert [
            item.text_content
            for item in stand.agent.chat_ctx.items
            if item.type == "message" and item.role == "user"
        ] == [weather]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_expired_request_closes_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ}))
        session = attach(monkeypatch, stand)
        stand.start(session)
        stand.open()
        task = waiting("a", PACKAGE)
        await request(stand, task)
        await until(lambda: len(session.calls) == 1)
        await stopped(stand, READ_TEXT)
        stand.agent.on_task_change(
            stand.put(replace(task, status=TaskStatus.RUNNING, approval=None))
        )
        await until(lambda: stand.agent.stream is None)
        assert stand.agent.stream_closed.is_set()
        await turn(stand, "Что нового?")
        assert spoken(session) == [NOTICE, PACKAGE_READING]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_button_on_waiting_request_keeps_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ}))
        attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await request(stand, waiting("b", created_at=2.0))
        await stopped(stand, READ_TEXT)
        assert await stand.agent.approve_from_page("b", "p1", "deny") == {"ok": True}
        assert stand.agent.stream is not None
        assert stand.agent.stream.queue == [1]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_prune_during_voice_decide_keeps_phrase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand)
        task = waiting("a", PACKAGE)
        await request(stand, task)
        await request(stand, waiting("b", created_at=2.0))
        await stopped(stand, READ_TEXT)
        await play(session)
        original = stand.backend.approve

        async def approve(
            run_id: str, choice: Literal["once", "deny"], approval: dict[str, Any]
        ) -> None:
            await original(run_id, choice, approval)
            stand.agent.on_task_change(
                stand.put(replace(task, status=TaskStatus.RUNNING, approval=None))
            )
            await asyncio.sleep(0)

        stand.backend.approve = approve  # type: ignore[method-assign]
        await stopped(stand, "Да.")
        await settle()
        assert spoken(session)[-1] == f"Разрешил. Запрос 2 из 2. {ROOT_READING}"
        assert stand.agent.stream is not None
        assert stand.agent.stream.queue == [2]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_prune_on_empty_queue_is_safe(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.agent.stream = Stream(queue=[], total=0, number=1, said="")
        await stand.agent._stream_prune()
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_results_wait_for_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Хватит.": sorted_("exit")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        stand.start(session)
        stand.open()
        done = finished("r")
        await stand.repo.save(done, NOW, arrival(done, NOW))
        stand.agent.enqueue(done)
        await settle()
        assert spoken(session) == [PACKAGE_READING]
        assert session.replies == []
        await stopped(stand, "Хватит.")
        await until(lambda: stand.repo.tasks["r"].delivered_at is not None)
        assert spoken(session) == [PACKAGE_READING, EXIT_TEXT, NOTICE]
        assert session.replies[0][0].startswith(EVENT_PROMPT)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_approval_gone_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand)
        stand.backend.approvals = [ApprovalNotActive("a")]
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        output = next(
            item
            for item in stand.agent.chat_ctx.items
            if item.type == "function_call_output" and "approval_failed" in item.output
        )
        assert output.is_error
        assert json.loads(output.output) == {
            "id": "a",
            "event": "approval_failed",
            "by": "voice",
            "error": APPROVAL_GONE,
        }
        assert approvals(stand, "a") == []
        assert spoken(session)[-1] == "Запрос уже снят. Возвращаюсь к разговору."
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_hermes_error_says_use_buttons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, sorter=FakeSorter({READ_TEXT: READ, "Да.": sorted_()}))
        session = attach(monkeypatch, stand)
        stand.backend.approvals = [Unavailable("down")]
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        assert spoken(session)[-1] == (
            "Не получилось передать ответ Hermes, ответьте кнопкой на экране. "
            "Возвращаюсь к разговору."
        )
        assert facts(stand.agent.chat_ctx)[-1][1]["error"] == APPROVAL_FAILED
        assert approvals(stand, "a") == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_danger_threshold_by_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Да.": sorted_(confidence=0.5)})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        await request(stand, waiting("a", PACKAGE))
        await stopped(stand, READ_TEXT)
        await play(session)
        await stopped(stand, "Да.")
        assert stand.repo.event(1).danger == Danger.MEDIUM
        assert stand.backend.approved == [("run_a", "once", PACKAGE)]
        for state, ask in zip(sorter.seen, sorter.asks, strict=True):
            body = sorter_body(SORTER_PROMPT, state, "d1-2B", ask=ask)
            assert list(body["questions"]) == (
                ["stream"] if ask == "stream" else ["kind", "read", "route"]
            )
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_expiry_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def expire(stand: Stand, answer: bool) -> list[object]:
        task = waiting("a", PACKAGE)
        session = attach(monkeypatch, stand)
        await request(stand, task)
        if answer:
            await stopped(stand, READ_TEXT)
            await play(session)
            await stopped(stand, "Да.")
        stand.agent.on_task_change(
            stand.put(replace(task, status=TaskStatus.RUNNING, approval=None))
        )
        await settle()
        assert stand.agent.waiting == {}
        await stand.agent.stop_delegation()
        return events_of(stand.agent.chat_ctx)

    async def main() -> None:
        sorter = FakeSorter({READ_TEXT: READ, "Да.": sorted_()})
        silent = Stand(tmp_path / "silent", sorter=sorter)
        assert (await expire(silent, False))[-1] == "approval_expired"
        assert facts(silent.agent.chat_ctx)[-1] == (
            "list_tasks",
            {"id": "a", "event": "approval_expired", "by": "hermes"},
        )
        voiced = Stand(tmp_path / "voiced", sorter=sorter)
        assert "approval_expired" not in await expire(voiced, True)

    asyncio.run(main())


def test_button_reply(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent, interrupts=[False, True])
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        result = await stand.agent.approve_from_page("a", "p1", "deny")
        assert result == {"ok": True}
        assert facts(stand.agent.chat_ctx)[-1] == (
            "list_tasks",
            {"id": "a", "event": "denied", "by": "button", "note": DENIED_NOTE},
        )
        await until(lambda: len(session.calls) == 2)
        await settle()
        assert spoken(session) == [NOTICE, "Отклонил."]
        assert session.replies == []
        assert stand.agent.pressed == {}
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reminder_once_before_expiry(tmp_path: Path) -> None:
    async def main() -> None:
        pauses: list[float] = []
        alarm = asyncio.Event()

        async def sleep(seconds: float) -> None:
            pauses.append(seconds)
            if seconds > 60:
                await alarm.wait()
            await asyncio.sleep(0)

        stand = Stand(tmp_path, approval_reminder_s=60, sleep=sleep)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        assert NOW + 300 - 60 - NOW in pauses
        alarm.set()
        await until(lambda: len(session.calls) == 2)
        assert [call[0] for call in session.calls] == [NOTICE, NOTICE]
        stand.agent.on_task_change(stand.repo.tasks["a"])
        await settle()
        assert len(session.calls) == 2
        assert session.replies == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reminder_skipped_after_expiry(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, approval_reminder_s=60, clock=lambda: NOW + 301)
        session = FakeSession(agent=stand.agent)
        task = waiting("a")
        await stand.repo.save(task, NOW, arrival(task, NOW))
        stand.agent.notified.add(1)
        stand.start(session)
        stand.open()
        stand.agent.on_task_change(task)
        await settle()
        assert stand.agent.timers == {1}
        assert session.calls == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_facts_survive_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        deny = "Не надо, отклони"
        sorter = FakeSorter({READ_TEXT: READ, deny: sorted_("deny")})
        stand = Stand(tmp_path, sorter=sorter)
        session = attach(monkeypatch, stand)
        stand.start(session)
        stand.open()
        await request(stand, waiting("a"))
        await until(lambda: len(session.calls) == 1)
        await stopped(stand, READ_TEXT)
        await stopped(stand, deny)
        await stand.agent.stop_delegation()
        data = stand.agent.chat_ctx.to_dict(
            exclude_function_call=False, exclude_timestamp=False
        )
        restored = llm.ChatContext.from_dict(data)
        instructions = stand.loader.load()
        agent = VocaAgent(
            loader=stand.loader,
            instructions=instructions,
            log=JsonlLog(tmp_path / "second.jsonl", session="t2"),
            cards=CardState(instructions),
            ctx_high=13926,
            ctx_low=6553,
            chat_ctx=restored,
        )
        assert [(name, output["event"]) for name, output in facts(agent.chat_ctx)] == [
            ("list_tasks", "denied"),
        ]

    asyncio.run(main())


def test_pending_summary_waits_for_next_turn(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary("## О чём говорили\nфакт 1", 50, 1200), hold=True)
        stand = Stand(tmp_path, limits=LIMITS, summarizer=fake, sorter=FakeSorter())
        agent = stand.agent
        await agent.update_chat_ctx(history(6))
        agent.maybe_compact()
        assert agent.pending is not None
        await request(stand, waiting("a"))
        await turn(stand, "Привет")
        assert agent.pending is not None
        assert summaries(agent) == 0
        fake.gate.set()
        await agent.pending.task
        await turn(stand, "Как дела?")
        assert agent.pending is None
        assert summaries(agent) == 1
        await agent.stop_delegation()

    asyncio.run(main())


def test_glue_reaches_turn_when_request_unrelated(tmp_path: Path) -> None:
    glued = "Попроси Гермеса создать папку отчёты, и в ней файл за ноябрь"

    async def main() -> None:
        sorter = FakeSorter({glued: READ})
        stand = Stand(tmp_path, sorter=sorter)
        await request(stand, waiting("a"))
        base = 1000.0
        ctx = stand.agent.chat_ctx.copy()
        ctx.add_message(
            role="user",
            content="Попроси Гермеса создать папку",
            id="fragment",
            metrics={
                "started_speaking_at": base + 98.0,
                "stopped_speaking_at": base + 100.0,
            },
        )
        ctx.add_message(role="assistant", content="Сейчас", id="cut", interrupted=True)
        await stand.agent.update_chat_ctx(ctx)
        turn_ctx = stand.agent.chat_ctx.copy()
        message = said("отчёты, и в ней файл за ноябрь", base + 101.5)
        await stand.agent.on_user_turn_completed(turn_ctx, message)
        assert message.text_content == glued
        assert sorter.seen == []
        assert stand.all_rows("sorter") == []
        ids = [item.id for item in turn_ctx.items]
        assert "fragment" not in ids and "cut" not in ids
        assert stand.agent.stream is None
        assert stand.backend.approved == []
        await stand.agent.stop_delegation()

    asyncio.run(main())
