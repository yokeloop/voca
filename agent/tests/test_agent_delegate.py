import asyncio
import itertools
import json
import shutil
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, Self, cast

import pytest
from livekit import rtc
from livekit.agents import RunContext, StopResponse, ToolError, llm, stt
from livekit.agents.voice import AgentSession
from livekit.agents.voice.agent_activity import ActivityClosedError
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
)

from voca.app.active import ActiveDevice
from voca.clientio.cards import CardState
from voca.clientio.history import HistoryChannel
from voca.config import DecisionConfig
from voca.conversation import agent as agent_module
from voca.conversation.agent import (
    EVENT_PROMPT,
    EVENT_RESULT_LIMIT,
    EVENT_SILENCE_S,
    NOT_ANSWERABLE,
    QUESTION_MARK,
    QUESTION_PROMPT,
    SPEECH_LIMIT,
    TOOL_RESULT_LIMIT,
    UNHEARD_RETRY_S,
    SkillOutcome,
    VocaAgent,
    clip,
    events_prompt,
    last_message_at,
    notification_view,
    question_prompt,
    records,
    result_outcome,
    task_view,
)
from voca.conversation.compaction import Limits
from voca.conversation.instructions import InstructionLoader
from voca.conversation.route import (
    ANSWER_CHECK_PROMPT,
    ANSWER_PHRASE,
    FAILED_PHRASE,
    PHRASES,
    QUESTION_UNKNOWN,
)
from voca.conversation.skills import SkillLimits
from voca.conversation.summarizer import Failure, Summarizer, Summary
from voca.conversation.verdict import Answer, Ask, DecisionFailure, Sorted
from voca.delegation.events import Event, EventKind, EventState, advance, arrival
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import (
    NotSteerable,
    OutcomeUnknown,
    Rejected,
    RunNotFound,
    RunState,
    Step,
)
from voca.delegation.service import DelegationService
from voca.delegation.sse import STEPS_KEPT
from voca.session.store import SessionRecorder, SessionStore
from voca.telemetry.jsonl import JsonlLog
from voca.tools.skills import SkillsTool

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"
NOW = 10.0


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
        self.posts: list[tuple[str, str]] = []
        self.gets: list[tuple[str, str | None]] = []
        self.stopped: list[tuple[str, str]] = []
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
        pass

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


REPLY = "Кстати, Hermes закончил поручение."


def opened() -> asyncio.Event:
    event = asyncio.Event()
    event.set()
    return event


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
        self.chat_items: list[llm.ChatItem] = []

    def exception(self) -> BaseException | None:
        return self.error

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
        self, reply: str = "Hermes не пояснил причину.", error: Exception | None = None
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
        self.replies: list[tuple[str, Any, bool]] = []
        self.current_speech: Any = None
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
        return FakeHandle(
            text,
            add_to_chat_ctx,
            self.events,
            self.agent,
            interrupted,
            gate,
            played,
        )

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
        return FakeHandle(
            REPLY,
            True,
            self.events,
            self.agent,
            interrupted,
            gate,
            played,
            error,
        )

    async def wait_for_idle(self) -> None:
        self.idles += 1
        self.events.append(("idle", ""))


class FakeTurn:
    def __init__(self) -> None:
        self.interrupted = False
        self.stop = asyncio.Event()

    def interrupt(self) -> None:
        self.interrupted = True
        self.stop.set()

    async def wait_if_not_interrupted(self, aw: list[asyncio.Future[Any]]) -> None:
        gathered = asyncio.ensure_future(asyncio.gather(*aw, return_exceptions=True))
        stopped = asyncio.ensure_future(self.stop.wait())
        await asyncio.wait({gathered, stopped}, return_when=asyncio.FIRST_COMPLETED)
        stopped.cancel()
        if not gathered.done():
            gathered.cancel()


def ctx(call_id: str, handle: FakeTurn | None = None) -> RunContext[Any]:
    return cast(
        RunContext[Any],
        SimpleNamespace(
            function_call=SimpleNamespace(call_id=call_id),
            speech_handle=handle or FakeTurn(),
        ),
    )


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


class Stand:
    def __init__(
        self,
        tmp_path: Path,
        *,
        limits: Limits | None = None,
        summarizer: Summarizer | None = None,
        chat_ctx: llm.ChatContext | None = None,
        action_silence_s: float = 0.5,
        sorter: "RouteSorter | None" = None,
        route_threshold: float | None = None,
        skill_model: Summarizer | None = None,
        agents: Sequence[tuple[str, str]] | None = None,
    ) -> None:
        directory = tmp_path / "instructions"
        shutil.copytree(EXAMPLE, directory, dirs_exist_ok=True)
        loader = InstructionLoader(directory)
        instructions = loader.load()
        self.events = tmp_path / "events.jsonl"
        self.repo = FakeRepo()
        self.backend = FakeBackend()
        self.service = DelegationService(
            self.repo, self.backend, run_timeout=900, clock=lambda: NOW, sleep=tick
        )
        self.agent = VocaAgent(
            loader=loader,
            instructions=instructions,
            log=JsonlLog(self.events, session="t"),
            cards=CardState(instructions),
            ctx_high=13926,
            ctx_low=6553,
            limits=limits,
            summarizer=summarizer,
            delegation=self.service,
            chat_ctx=chat_ctx,
            action_silence_s=action_silence_s,
            approval_reminder_s=0,
            sorter=sorter,
            sorter_prompt=DecisionConfig().sorter_prompt(),
            route_threshold=route_threshold,
            skills=SkillsTool(directory / "skills", SkillLimits()),
            skill_model=skill_model,
            **({} if agents is None else {"agents": agents}),
        )
        self.service.on_change = self.agent.on_task_change
        self.history = asyncio.Event()

    async def sent(self) -> None:
        await self.history.wait()

    def start(self, session: FakeSession) -> None:
        self.agent.start_delivery(cast(AgentSession[Any], session), self.sent)

    def open(self) -> None:
        self.agent.set_present(True)
        self.history.set()

    def rows(self, key: str) -> list[dict[str, object]]:
        found = [
            json.loads(line)
            for line in self.events.read_text(encoding="utf-8").splitlines()
        ]
        return [
            row for row in found if row["kind"] == "task" and row["tool_call_id"] == key
        ]

    def put(self, task: Task) -> Task:
        self.repo.tasks[task.tool_call_id] = task
        return task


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


def test_delegate_returns_at_once(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession()
        stand.start(session)
        stand.open()
        reply = await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        assert reply.reply_required is False
        assert stand.repo.tasks["call-1"].status == TaskStatus.RUNNING
        assert stand.backend.posts == [("call-1", "сделай")]
        rows = stand.rows("call-1")
        assert [row["status"] for row in rows] == ["queued", "running"]
        assert {row["delivered"] for row in rows} == {False}
        await settle()
        assert session.calls == [
            ("Поручил Hermes: «сделай». Сообщу результат.", True, False)
        ]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def schemas(agent: VocaAgent) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for tool in agent.tools:
        if isinstance(tool, llm.FunctionTool):
            found.append(llm.utils.build_legacy_openai_schema(tool))
        elif isinstance(tool, llm.RawFunctionTool):
            found.append(tool.info.raw_schema)
    return found


def test_delegate_schema_single_agent(tmp_path: Path) -> None:
    plain = schemas(Stand(tmp_path).agent)
    assert any(item["function"]["name"] == "delegate" for item in plain)
    assert schemas(Stand(tmp_path, agents=()).agent) == plain
    one = Stand(tmp_path, agents=[("hermes", "Hermes agent.")]).agent
    assert schemas(one) == plain
    assert one.chat_ctx.copy().items == Stand(tmp_path).agent.chat_ctx.copy().items


def test_delegate_many_agents(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(
            tmp_path,
            agents=[("hermes", "Hermes agent. Умения: Код."), ("mypi", "Задачи mypi.")],
        )
        second = FakeBackend()
        stand.service.agents = {"hermes": stand.backend, "mypi": second}
        second.created = ["run_m"]
        second.runs["run_m"] = [RunState("run_m", TaskStatus.RUNNING)]
        tools = [
            tool
            for tool in stand.agent.tools
            if isinstance(tool, llm.FunctionTool) and tool.id == "delegate"
        ]
        assert len(tools) == 1
        (tool,) = tools
        schema = llm.utils.build_legacy_openai_schema(tool)["function"]
        assert set(schema["parameters"]["properties"]) == {"task", "agent"}
        assert "hermes — Hermes agent. Умения: Код." in schema["description"]
        assert "mypi — Задачи mypi." in schema["description"]
        assert "без него — hermes" in schema["description"]
        stand.start(FakeSession())
        stand.open()
        reply = await asyncio.wait_for(tool(ctx("call-1"), "сделай", "mypi"), 1)
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        assert stand.repo.tasks["call-1"].agent == "mypi"
        assert second.posts == [("call-1", "сделай")]
        assert stand.backend.posts == []
        with pytest.raises(ToolError, match="Нет агента nope; есть: hermes, mypi"):
            await tool(ctx("call-2"), "сделай", "nope")
        assert "call-2" not in stand.repo.tasks
        stand.backend.created = ["run_h"]
        stand.backend.runs["run_h"] = [RunState("run_h", TaskStatus.RUNNING)]
        await asyncio.wait_for(tool(ctx("call-3"), "ещё"), 1)
        assert stand.backend.posts == [("call-3", "ещё")]
        assert stand.repo.tasks["call-3"].agent is None
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_starts_follow(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        stand.start(FakeSession())
        stand.open()
        await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        await until(lambda: ("run_1", None) in stand.backend.follows)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_steps_silent(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        stand.backend.streams["run_1"] = [
            [
                {
                    "event": "tool.started",
                    "seq": 0,
                    "tool": "read_file",
                    "preview": "секретный_файл.txt",
                }
            ]
        ]
        stand.start(FakeSession())
        stand.open()
        await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        await until(lambda: bool(stand.repo.steps.get("call-1")))
        await settle()
        [step] = await stand.repo.list_steps("call-1")
        assert step.preview == "секретный_файл.txt"
        assert "секретный_файл" not in stand.events.read_text(encoding="utf-8")
        assert [row["status"] for row in stand.rows("call-1")] == ["queued", "running"]
        assert stand.agent.queue.empty()
        await stand.agent.stop_delegation()

    asyncio.run(main())


def user_state(agent: VocaAgent, old: str, new: str) -> None:
    agent.on_user_state(
        UserStateChangedEvent(
            old_state=cast(Any, old), new_state=cast(Any, new), created_at=agent.clock()
        )
    )


def transcribed(agent: VocaAgent, text: str, *, final: bool = True) -> None:
    agent.on_user_transcribed(
        UserInputTranscribedEvent(
            transcript=text, is_final=final, created_at=agent.clock()
        )
    )


def test_delegate_holds_while_user_speaks(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession()
        stand.start(session)
        stand.open()
        user_state(stand.agent, "listening", "speaking")
        call = asyncio.ensure_future(stand.agent.delegate(ctx("call-1"), "сделай"))
        await asyncio.sleep(0.1)
        assert not call.done()
        assert stand.backend.posts == []
        user_state(stand.agent, "speaking", "listening")
        await asyncio.sleep(0.15)
        assert not call.done()
        assert stand.backend.posts == []
        transcribed(stand.agent, "и ещё отчёт")
        final = asyncio.get_running_loop().time()
        await asyncio.sleep(0.02)
        assert not call.done()
        reply = await asyncio.wait_for(call, 1)
        assert asyncio.get_running_loop().time() - final >= 0.05
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        assert stand.backend.posts == [("call-1", "сделай")]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_not_sent_after_final_when_turn_interrupted(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        session = FakeSession()
        stand.start(session)
        stand.open()
        turn = FakeTurn()
        call = asyncio.ensure_future(stand.agent.delegate(ctx("call-1", turn), "x"))
        user_state(stand.agent, "listening", "speaking")
        user_state(stand.agent, "speaking", "listening")
        await asyncio.sleep(0.1)
        assert not call.done()
        transcribed(stand.agent, "отчёты", final=False)
        await asyncio.sleep(0.1)
        assert not call.done()
        transcribed(stand.agent, "отчёты")
        turn.interrupt()
        reply = await asyncio.wait_for(call, 1)
        assert json.loads(reply.output) == {"id": "call-1", "event": "not_sent"}
        assert stand.backend.posts == []
        assert stand.repo.tasks == {}
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_without_continuation_keeps_delay(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession()
        stand.start(session)
        stand.open()
        user_state(stand.agent, "listening", "speaking")
        user_state(stand.agent, "speaking", "listening")
        transcribed(stand.agent, "сделай")
        quiet = asyncio.get_running_loop().time()
        reply = await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        waited = asyncio.get_running_loop().time() - quiet
        assert 0.05 <= waited < 0.5
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_final_wait_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_module, "FINAL_WAIT_S", 0.1)

    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession()
        stand.start(session)
        stand.open()
        user_state(stand.agent, "listening", "speaking")
        user_state(stand.agent, "speaking", "listening")
        quiet = asyncio.get_running_loop().time()
        reply = await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        assert asyncio.get_running_loop().time() - quiet >= 0.1
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        await stand.agent.stop_delegation()

    asyncio.run(main())


class NoiseSorter:
    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure:
        return Sorted("noise", 0.9, 10)


def test_dropped_noise_releases_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_module, "FINAL_WAIT_S", 5.0)

    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        stand.agent.sorter = NoiseSorter()
        stand.agent.sorter_prompt = DecisionConfig().sorter_prompt()
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession()
        stand.start(session)
        stand.open()
        call = asyncio.ensure_future(stand.agent.delegate(ctx("call-1"), "сделай"))
        user_state(stand.agent, "listening", "speaking")
        user_state(stand.agent, "speaking", "listening")
        await asyncio.sleep(0.1)
        assert not call.done()

        async def source() -> Any:
            yield stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[stt.SpeechData(language="ru", text="Угу")],
            )

        out = [event async for event in stand.agent._screen(source(), lambda: True)]
        assert out == []
        dropped = asyncio.get_running_loop().time()
        reply = await asyncio.wait_for(call, 2)
        waited = asyncio.get_running_loop().time() - dropped
        assert 0.04 <= waited < 1.0
        assert json.loads(reply.output) == {"id": "call-1", "event": "submitted"}
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_not_sent_when_turn_interrupted(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, action_silence_s=0.05)
        session = FakeSession()
        stand.start(session)
        stand.open()
        user_state(stand.agent, "listening", "speaking")
        turn = FakeTurn()
        call = asyncio.ensure_future(stand.agent.delegate(ctx("call-1", turn), "x"))
        await asyncio.sleep(0.02)
        turn.interrupt()
        reply = await asyncio.wait_for(call, 1)
        assert isinstance(reply, llm.ToolResult)
        assert reply.reply_required is False
        assert json.loads(reply.output) == {"id": "call-1", "event": "not_sent"}
        assert stand.backend.posts == []
        await settle()
        assert session.calls == []
        assert stand.repo.tasks == {}
        await stand.agent.stop_delegation()

    asyncio.run(main())


@pytest.mark.parametrize(
    ("created", "status"),
    [
        ([Rejected("503")], TaskStatus.FAILED),
        ([OutcomeUnknown(), OutcomeUnknown()], TaskStatus.QUEUED),
    ],
)
def test_delegate_unavailable_marks_delivered(
    tmp_path: Path, created: list[Exception], status: TaskStatus
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = created
        session = FakeSession()
        stand.start(session)
        stand.open()
        with pytest.raises(ToolError, match="Делегирование сейчас недоступно"):
            await stand.agent.delegate(ctx("call-1"), "сделай")
        task = stand.repo.tasks["call-1"]
        assert task.status == status
        assert task.error == "unavailable"
        assert task.delivered_at is not None
        await settle()
        assert session.calls == []
        assert stand.agent.queued == set()
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delivery_waits_for_presence_and_history(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [
            RunState("run_1", TaskStatus.SUCCEEDED, result="Ответ.")
        ]
        session = FakeSession()
        stand.start(session)
        await stand.agent.delegate(ctx("call-1"), "сделай")
        await until(lambda: stand.repo.tasks["call-1"].status == TaskStatus.SUCCEEDED)
        await settle()
        assert len(session.calls) == 1
        stand.agent.set_present(True)
        await settle()
        assert len(session.calls) == 1
        stand.history.set()
        await until(lambda: len(session.replies) == 1)
        assert session.replies[0][1] == "none"
        assert session.replies[0][2] is True
        assert "Ответ." in session.replies[0][0]
        assert EVENT_PROMPT in session.replies[0][0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_no_delivery_without_active_device(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [
            RunState("run_1", TaskStatus.SUCCEEDED, result="Ответ.")
        ]
        permissions: list[dict[str, Any]] = []
        room = SimpleNamespace(
            remote_participants={"user-a": object(), "user-b": object()},
            local_participant=SimpleNamespace(
                set_track_subscription_permissions=lambda **kwargs: permissions.append(
                    kwargs
                )
            ),
        )
        stub = SimpleNamespace(
            set_active=lambda identity: None,
            publish=lambda: None,
            send_tasks=lambda identity: None,
            send=lambda identity: None,
        )
        device = ActiveDevice(
            cast(rtc.Room, room),
            lambda identity: None,
            cast(CardState, stub),
            cast(HistoryChannel, stub),
            stand.agent.set_present,
            cast(JsonlLog, SimpleNamespace(device="")),
        )
        device.joined("user-a")
        device.joined("user-b")
        stand.history.set()
        session = FakeSession()
        stand.start(session)
        device.left("user-a")
        del room.remote_participants["user-a"]
        await stand.agent.delegate(ctx("call-1"), "сделай")
        await until(lambda: stand.repo.tasks["call-1"].status == TaskStatus.SUCCEEDED)
        await settle()
        assert session.replies == []
        assert device.claim("user-b") == {"ok": True}
        await until(lambda: len(session.replies) == 1)
        assert "Ответ." in session.replies[0][0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delivery_once_per_task(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = stand.put(finished("a"))
        session = FakeSession()
        stand.start(session)
        stand.agent.on_task_change(task)
        await stand.agent.enqueue_undelivered()
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        stand.agent.enqueue(task)
        await settle()
        assert len(session.replies) == 1
        assert stand.repo.tasks["a"].delivered_at is not None
        last = stand.rows("a")[-1]
        assert last["delivered"] is True
        assert last["interrupted"] is False
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_skill_announcement_shares_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        passes: list[str] = []
        speak = stand.agent._speak_events

        async def counted(session: AgentSession[Any], first: str) -> bool:
            passes.append(first)
            return await speak(session, first)

        monkeypatch.setattr(stand.agent, "_speak_events", counted)
        ready = "Скилл «alpha» готов: Альфа."
        stand.agent.skill_outcomes["skill:x"] = SkillOutcome(
            "create",
            "alpha",
            True,
            ready,
            {"event": "written", "op": "create", "name": "alpha"},
        )
        stand.agent._put("skill:x")
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await settle()
        assert passes == ["skill:x"]
        spoken = [event for event in session.events if event[0] in ("say", "reply")]
        assert spoken[0] == ("say", ready)
        assert spoken[1][0] == "reply"
        assert len(session.replies) == 1
        assert stand.agent.skill_outcomes == {}
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delivered_at_after_playout(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        gate = asyncio.Event()
        session = FakeSession(gates=[gate])
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert stand.repo.tasks["a"].delivered_at is None
        gate.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_interrupted_delivery_repeated(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = stand.put(finished("a"))
        session = FakeSession(interrupts=[True, False])
        stand.start(session)
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        kinds = [kind for kind, _ in session.events]
        first = kinds.index("reply")
        second = kinds.index("reply", first + 1)
        assert "idle" in kinds[first:second]
        rows = stand.rows("a")
        assert any(
            row["interrupted"] is True and row["delivered"] is False for row in rows
        )
        assert rows[-1]["interrupted"] is False
        assert rows[-1]["delivered"] is True
        stand.agent.enqueue(task)
        await stand.agent.enqueue_undelivered()
        await settle()
        assert len(session.replies) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_unheard_delivery_repeated(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        gate = asyncio.Event()
        session = FakeSession(played=["", None], gates=[opened(), gate])
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert stand.repo.tasks["a"].delivered_at is None
        gate.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_unheard_delivery_waits_before_repeat(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        pauses: list[float] = []
        release = asyncio.Event()

        async def sleep(seconds: float) -> None:
            if seconds == UNHEARD_RETRY_S:
                pauses.append(seconds)
                await release.wait()
            else:
                pauses.append(seconds)

        stand.service.sleep = sleep
        session = FakeSession(played=["", None])
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: pauses == [EVENT_SILENCE_S, UNHEARD_RETRY_S])
        await settle()
        assert len(session.replies) == 1
        release.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_interrupted_delivery_waits_for_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        pauses: list[float] = []
        release = asyncio.Event()

        async def sleep(seconds: float) -> None:
            pauses.append(seconds)
            if len(pauses) == 2:
                await release.wait()

        stand.service.sleep = sleep
        gate = asyncio.Event()
        session = FakeSession(interrupts=[True, False], gates=[gate, opened()])
        monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: len(session.replies) == 1)
        stand.agent.on_agent_state(
            AgentStateChangedEvent(old_state="thinking", new_state="speaking")
        )
        stand.agent.on_agent_state(
            AgentStateChangedEvent(old_state="speaking", new_state="listening")
        )
        gate.set()
        await until(lambda: pauses == [EVENT_SILENCE_S, EVENT_SILENCE_S])
        await settle()
        assert len(session.replies) == 1
        release.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reply_on_closing_session_keeps_task_undelivered(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.start(FakeSession(closing=True))
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        deliverer = stand.agent.deliverer
        assert deliverer is not None
        await until(deliverer.done)
        assert stand.repo.tasks["a"].delivered_at is None
        assert len(results(stand.agent)) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


LONG = " ".join(f"Фраза {n} о маршруте." for n in range(40))
PLAYED = "Кстати, Hermes закончил: фраза 0"
DUMP: dict[str, Any] = {
    "exclude_function_call": False,
    "exclude_timestamp": False,
    "exclude_config_update": True,
}


def results(agent: VocaAgent) -> list[llm.ChatItem]:
    return [
        item
        for item in agent.chat_ctx.items
        if item.type in ("function_call", "function_call_output")
    ]


def check_result(agent: VocaAgent, task: Task, outcome: dict[str, str]) -> None:
    call, output = results(agent)
    assert isinstance(call, llm.FunctionCall)
    assert isinstance(output, llm.FunctionCallOutput)
    assert call.name == "delegate"
    assert json.loads(call.arguments) == {"task": task.text}
    assert output.call_id == call.call_id
    assert json.loads(output.output) == outcome


def test_interrupted_delivery_puts_full_result_in_context(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        stand = Stand(tmp_path)
        task = stand.put(finished("a", LONG))
        gate = asyncio.Event()
        session = FakeSession(
            agent=stand.agent,
            interrupts=[True, False],
            played=[PLAYED, None],
            gates=[opened(), gate],
        )
        stand.start(session)
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert stand.repo.tasks["a"].delivered_at is None
        gate.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()
        return stand.agent

    agent = asyncio.run(main())
    check_result(agent, finished("a"), {"status": "succeeded", "result": LONG})
    items = agent.chat_ctx.items
    assert [item.type for item in items] == [
        "function_call",
        "function_call_output",
        "message",
        "message",
    ]
    assert items[2].text_content == PLAYED
    assert items[3].text_content == REPLY


def test_long_delivery_puts_whole_result_in_context(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        stand = Stand(tmp_path)
        task = stand.put(finished("a", LONG))
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()
        return stand.agent

    agent = asyncio.run(main())
    assert agent.chat_ctx.items[-1].text_content == REPLY
    check_result(agent, finished("a"), {"status": "succeeded", "result": LONG})


def test_failed_delivery_puts_reason_in_context(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        stand = Stand(tmp_path)
        task = stand.put(
            Task("b", "t", TaskStatus.FAILED, created_at=1.0, error="timeout")
        )
        stand.start(FakeSession(agent=stand.agent))
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: stand.repo.tasks["b"].delivered_at is not None)
        await stand.agent.stop_delegation()
        return stand.agent

    agent = asyncio.run(main())
    check_result(
        agent,
        finished("b"),
        {"status": "failed", "error": "не дождался результата", "detail": "timeout"},
    )
    assert results(agent)[1].is_error is True
    assert json.loads(result_outcome(failed("HTTP 500 boom"))) == {
        "status": "failed",
        "error": "Hermes вернул ошибку",
        "detail": "HTTP 500 boom",
    }
    assert json.loads(result_outcome(failed(""))) == {
        "status": "failed",
        "error": "Hermes вернул ошибку",
    }


def test_denied_delivery_marks_context(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        stand = Stand(tmp_path)
        task = stand.put(finished("b"))
        stand.repo.events[("b", "approval", "p1")] = Event(
            "b",
            EventKind.APPROVAL,
            "p1",
            EventState.CLOSED,
            0.5,
            0.5,
            closed_reason="denied",
            id=1,
        )
        stand.start(FakeSession(agent=stand.agent))
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: stand.repo.tasks["b"].delivered_at is not None)
        await stand.agent.stop_delegation()
        return stand.agent

    agent = asyncio.run(main())
    check_result(
        agent,
        finished("b"),
        {"status": "succeeded", "result": "Ответ.", "approval": "denied"},
    )
    assert json.loads(result_outcome(finished("b"))) == {
        "status": "succeeded",
        "result": "Ответ.",
    }


def test_result_in_context_once_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "sessions.sqlite3"

    async def first() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a", LONG))
        stand.start(FakeSession(agent=stand.agent))
        stand.agent.enqueue(stand.repo.tasks["a"])
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()
        store = SessionStore.open(path)
        recorder = SessionRecorder(store, store.open_session().id)
        recorder.flush(stand.agent.chat_ctx.to_dict(**DUMP))
        store.close()

    async def second() -> VocaAgent:
        store = SessionStore.open(path)
        restored = llm.ChatContext.from_dict(store.open_session().context)
        store.close()
        stand = Stand(tmp_path, chat_ctx=restored)
        check_result(
            stand.agent, finished("a"), {"status": "succeeded", "result": LONG}
        )
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a", LONG)))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()
        return stand.agent

    asyncio.run(first())
    agent = asyncio.run(second())
    check_result(agent, finished("a"), {"status": "succeeded", "result": LONG})
    spoken = [item for item in agent.chat_ctx.items if item.type == "message"]
    assert len(spoken) == 2


def test_recovered_undelivered_spoken_together(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.put(finished("a", "Первая.", 1.0))
        stand.put(Task("b", "t", TaskStatus.FAILED, created_at=2.0, error="timeout"))
        stand.put(Task("c", "t", TaskStatus.RUNNING, created_at=3.0, run_id="run_c"))
        stand.backend.runs["run_c"] = [
            RunState("run_c", TaskStatus.SUCCEEDED, result="Третья.")
        ]
        gate = asyncio.Event()
        session = FakeSession(gates=[gate])
        await stand.agent.enqueue_undelivered()
        stand.start(session)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        stand.agent.start_recover()
        await until(lambda: stand.repo.tasks["c"].status == TaskStatus.SUCCEEDED)
        await settle()
        assert len(session.replies) == 1
        assert "Первая." in session.replies[0][0]
        assert "не дождался результата" in session.replies[0][0]
        gate.set()
        await until(
            lambda: all(stand.repo.tasks[key].delivered_at is not None for key in "abc")
        )
        assert len(session.replies) == 2
        assert "Третья." in session.replies[1][0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_result_during_pending_summary_stays(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        fake = FakeSummarizer(Summary("## О чём говорили\nфакт 1", 50, 1200), hold=True)
        stand = Stand(tmp_path, limits=LIMITS, summarizer=fake)
        agent = stand.agent
        await agent.update_chat_ctx(history(6))
        agent.maybe_compact()
        assert agent.pending is not None
        stand.start(FakeSession(agent=agent))
        agent.enqueue(stand.put(finished("a", "Результат.")))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        fake.gate.set()
        assert agent.pending is not None
        await agent.pending.task
        await agent.on_user_turn_completed(
            agent.chat_ctx.copy(), llm.ChatMessage(role="user", content=["Привет"])
        )
        await agent.stop_delegation()
        return agent

    agent = asyncio.run(main())
    items = agent.chat_ctx.items
    summaries = [
        n
        for n, item in enumerate(items)
        if item.type == "message" and item.extra.get("voca_summary")
    ]
    spoken = [
        n
        for n, item in enumerate(items)
        if item.type == "message" and item.text_content == REPLY
    ]
    assert len(summaries) == 1
    assert len(spoken) == 1
    assert spoken[0] > summaries[0]


def test_stop_delegation_cancels(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        await stand.agent.delegate(ctx("call-1"), "сделай")
        stand.agent.start_recover()
        stand.start(FakeSession())
        await settle()
        assert stand.agent.background
        await stand.agent.stop_delegation()
        assert stand.agent.background == set()
        deliverer = stand.agent.deliverer
        assert deliverer is not None
        assert deliverer.done()

    asyncio.run(main())


def test_no_background_after_stop_delegation(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        await stand.agent.stop_delegation()
        assert await stand.agent.delegate(ctx("call-1"), "сделай")
        stand.agent.start_recover()
        stand.start(FakeSession())
        assert stand.agent.background == set()
        assert stand.agent.deliverer is None
        assert stand.repo.tasks["call-1"].is_open

    asyncio.run(main())


class CancellingSession(FakeSession):
    def __init__(self, *, cancel_on: set[int], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.cancel_on = cancel_on

    async def wait_for_idle(self) -> None:
        self.idles += 1
        self.events.append(("idle", ""))
        if self.idles in self.cancel_on:
            eou = asyncio.ensure_future(asyncio.sleep(10))
            asyncio.get_running_loop().call_soon(eou.cancel)
            await asyncio.shield(eou)


class StuckSession(FakeSession):
    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def wait_for_idle(self) -> None:
        self.idles += 1
        self.events.append(("idle", ""))
        await self.release.wait()
        raise ActivityClosedError()


def test_cancelled_idle_keeps_delivery(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = CancellingSession(interrupts=[True, False], cancel_on={2})
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        deliverer = stand.agent.deliverer
        assert deliverer is not None
        assert not deliverer.done()
        stand.agent.enqueue(stand.put(finished("b")))
        task = waiting("c")
        await stand.repo.save(task, NOW, arrival(task, NOW))
        stand.agent.on_task_change(task)
        await until(
            lambda: (
                stand.repo.tasks["b"].delivered_at is not None
                and ("say", "Hermes просит разрешения.") in session.events
            )
        )
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_stop_delegation_cancels_idle_wait(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = StuckSession()
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: session.idles == 1)
        stopping = asyncio.ensure_future(stand.agent.stop_delegation())
        await asyncio.wait({stopping}, timeout=1)
        deliverer = stand.agent.deliverer
        assert deliverer is not None
        try:
            assert deliverer.done()
            assert deliverer.cancelled()
        finally:
            session.release.set()
            await stopping

    with caplog.at_level("ERROR", logger="voca.tasks"):
        asyncio.run(main())
    assert not any(
        "delivery loop stopped" in record.message for record in caplog.records
    )


def test_delivery_exit_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.start(FakeSession())
        stand.open()
        await settle()
        deliverer = stand.agent.deliverer
        assert deliverer is not None
        deliverer.cancel()
        await settle()

    with caplog.at_level("ERROR", logger="voca.tasks"):
        asyncio.run(main())
    assert (
        sum("delivery loop stopped" in record.message for record in caplog.records) == 1
    )


def failed(error: str) -> Task:
    return Task("k", "t", TaskStatus.FAILED, created_at=0.0, error=error)


def sentence(letter: str, length: int) -> str:
    return letter * (length - 1) + "."


def test_clip() -> None:
    first, second, third = (sentence(letter, 120) for letter in "абв")
    clipped = clip(f"{first} {second} {third}")
    assert len(clipped) <= SPEECH_LIMIT
    assert clipped.endswith(".")
    long = " ".join(["слово"] * 70)
    cut = clip(long)
    assert len(cut) <= SPEECH_LIMIT
    assert long.startswith(cut)
    assert not cut.endswith(" ")
    assert len(cut) > SPEECH_LIMIT - 10
    assert clip("раз\nдва\n\n  три") == "раз два три"


def test_clip_short_preamble_keeps_words() -> None:
    lines = "\n".join(f"- строка {n} без точки в конце" for n in range(100))
    digest = f"Готово, вот сводка.\n{lines}"
    cut = clip(digest, EVENT_RESULT_LIMIT, words=True)
    assert EVENT_RESULT_LIMIT // 2 <= len(cut) <= EVENT_RESULT_LIMIT
    assert " ".join(digest.split()).startswith(cut)
    assert clip(digest, EVENT_RESULT_LIMIT) == "Готово, вот сводка."
    task = finished("a", digest)
    event = Event("a", EventKind.RESULT, "", EventState.ARRIVED, 0.0, 0.0, id=1)
    for view in (
        notification_view(event, task, 0.0, result_limit=EVENT_RESULT_LIMIT),
        task_view(task, result_limit=EVENT_RESULT_LIMIT),
    ):
        assert view["result"] == cut
    assert notification_view(event, task, 0.0)["result"] == "Готово, вот сводка."
    text = " ".join(sentence(letter, 700) for letter in "абв")
    kept = clip(text, EVENT_RESULT_LIMIT, words=True)
    assert kept == " ".join(sentence(letter, 700) for letter in "аб")


def test_delegate_speaks_task_text(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.open()
        text = "Найди расписание автобусов из Лединци в Нови Сад"
        reply = await stand.agent.delegate(ctx("call-1"), text)
        assert reply.reply_required is False
        ack = f"Поручил Hermes: «{text}». Сообщу результат."
        assert session.calls == [(ack, True, False)]
        assert "Поручение принято" not in reply.output
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_delegate_asks_model_when_not_spoken(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        stand.backend.created = ["run_1", "run_2"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        stand.backend.runs["run_2"] = [RunState("run_2", TaskStatus.RUNNING)]
        reply = await stand.agent.delegate(ctx("call-1"), "сделай")
        assert reply.reply_required is True
        stand.start(FakeSession(closing=True))
        reply = await stand.agent.delegate(ctx("call-2"), "сделай")
        assert reply.reply_required is True
        await stand.agent.stop_delegation()

    with caplog.at_level("WARNING", logger="voca.tasks"):
        asyncio.run(main())
    assert sum("not spoken" in record.message for record in caplog.records) == 2


def test_event_record_not_in_context(tmp_path: Path) -> None:
    async def main() -> VocaAgent:
        stand = Stand(tmp_path)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()
        return stand.agent

    agent = asyncio.run(main())
    items = agent.chat_ctx.items
    assert not any(item.type == "message" and item.role == "system" for item in items)
    assert not any(
        EVENT_PROMPT in (item.text_content or "")
        for item in items
        if item.type == "message"
    )
    found = records(agent.chat_ctx)
    assert [item.kind for item in found] == [
        "function_call",
        "function_call_output",
        "message",
    ]
    assert found[0].text.startswith("delegate(")
    assert found[2].role == "assistant"
    assert found[2].text == REPLY
    assert last_message_at(agent.chat_ctx) == items[-1].created_at
    dumped = json.dumps(agent.chat_ctx.to_dict(**DUMP), ensure_ascii=False)
    assert EVENT_PROMPT not in dumped


def silence_stand(tmp_path: Path) -> tuple[Stand, list[float], asyncio.Event]:
    stand = Stand(tmp_path)
    pauses: list[float] = []
    release = asyncio.Event()

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)
        await release.wait()

    stand.service.sleep = sleep
    return stand, pauses, release


def test_event_waits_for_silence(tmp_path: Path) -> None:
    async def main() -> None:
        stand, pauses, release = silence_stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: pauses == [EVENT_SILENCE_S])
        await settle()
        assert session.replies == []
        user_state(stand.agent, "listening", "speaking")
        release.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert pauses == [EVENT_SILENCE_S, EVENT_SILENCE_S]
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_final_transcript_restarts_silence(tmp_path: Path) -> None:
    async def main() -> None:
        stand, pauses, release = silence_stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: pauses == [EVENT_SILENCE_S])
        transcribed(stand.agent, "текст", final=False)
        transcribed(stand.agent, "текст")
        release.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert pauses == [EVENT_SILENCE_S, EVENT_SILENCE_S]
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_event_after_agent_answer_without_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        pauses: list[float] = []

        async def sleep(seconds: float) -> None:
            pauses.append(seconds)

        stand.service.sleep = sleep
        session = FakeSession()
        monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
        stand.start(session)
        stand.agent.on_agent_state(
            AgentStateChangedEvent(old_state="listening", new_state="speaking")
        )
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 1
        assert pauses == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_two_events_one_reply(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a", "Ответ.", 1.0)))
        stand.agent.enqueue(
            stand.put(
                Task("b", "t", TaskStatus.FAILED, created_at=2.0, error="timeout")
            )
        )
        stand.open()
        await until(
            lambda: all(stand.repo.tasks[key].delivered_at is not None for key in "ab")
        )
        assert len(session.replies) == 1
        record = session.replies[0][0]
        assert '"id": "a"' in record
        assert '"id": "b"' in record
        assert "Ответ." in record
        assert "не дождался результата" in record
        for key in "ab":
            last = stand.rows(key)[-1]
            assert last["interrupted"] is False
            assert last["delivered"] is True
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_event_record_uses_notification_view(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = finished("a")
        await stand.repo.save(task, NOW, arrival(task, NOW))
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        (event,) = stand.repo.events.values()
        view = notification_view(event, task, NOW, result_limit=EVENT_RESULT_LIMIT)
        assert view["kind"] == "result"
        assert isinstance(view["id"], str)
        assert session.replies[0][0] == events_prompt([view])
        body = session.replies[0][0].split("\n", 1)[1]
        assert json.loads(body) == {"events": [view]}
        await stand.agent.stop_delegation()

    asyncio.run(main())


DIGEST = (
    "Готово, вот сводка.\n\n## Итог\n"
    + "- работа по задачам потока шла всю неделю без остановок и сбоев\n" * 5
    + "- **99 коммитов** в main, последний — слияние VOCA-78\n"
    + "- открыт один PR, он ждёт ручной проверки инженера\n" * 18
)


def test_event_reply_has_full_result(tmp_path: Path) -> None:
    async def main(result: str) -> str:
        stand = Stand(tmp_path / str(len(result)))
        task = finished("a", result)
        await stand.repo.save(task, NOW, arrival(task, NOW))
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await stand.agent.stop_delegation()
        body = session.replies[0][0].split("\n", 1)[1]
        found: str = json.loads(body)["events"][0]["result"]
        return found

    assert " ".join(DIGEST.split()).index("99 коммитов") > TOOL_RESULT_LIMIT
    assert 1200 < len(DIGEST) < 1400
    assert asyncio.run(main(DIGEST)) == " ".join(DIGEST.split())
    long = asyncio.run(main("слово " * 600))
    assert TOOL_RESULT_LIMIT < len(long) <= EVENT_RESULT_LIMIT


def test_tool_views_keep_tool_limit() -> None:
    task = finished("a", "слово " * 3800)
    event = Event("a", EventKind.RESULT, "", EventState.ARRIVED, 0.0, 0.0, id=1)
    assert len(notification_view(event, task, 0.0)["result"]) <= TOOL_RESULT_LIMIT
    assert len(task_view(task)["result"]) <= TOOL_RESULT_LIMIT
    for view in (
        notification_view(event, task, 0.0, result_limit=EVENT_RESULT_LIMIT),
        task_view(task, result_limit=EVENT_RESULT_LIMIT),
    ):
        assert TOOL_RESULT_LIMIT < len(view["result"]) <= EVENT_RESULT_LIMIT


def test_interrupted_reply_keeps_event_open(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        gate = asyncio.Event()
        session = FakeSession(interrupts=[True, False], gates=[opened(), gate])
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert stand.repo.tasks["a"].delivered_at is None
        last = stand.rows("a")[-1]
        assert last["interrupted"] is True
        assert last["delivered"] is False
        gate.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_failed_reply_waits_for_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        session = FakeSession(errors=[RuntimeError("llm"), None])
        monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("a")))
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert len(session.replies) == 1
        assert stand.repo.tasks["a"].delivered_at is None
        stand.agent.on_agent_state(
            AgentStateChangedEvent(old_state="listening", new_state="speaking")
        )
        await settle()
        assert len(session.replies) == 1
        user_state(stand.agent, "listening", "speaking")
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_events_prompt() -> None:
    prompt = events_prompt([{"id": "1"}])
    assert prompt.startswith(EVENT_PROMPT)
    assert prompt.endswith('{"events": [{"id": "1"}]}')


def test_event_prompt_asks_for_substance() -> None:
    assert "числа, имена, выводы" in EVENT_PROMPT
    assert "как есть" in EVENT_PROMPT
    assert "своими словами" not in EVENT_PROMPT
    assert "не читай" not in EVENT_PROMPT


APPROVAL = {
    "description": "delete in root path",
    "command": "rm -r /tmp/x",
    "choices": ["once", "deny", "session", "always"],
    "request_id": "p1",
    "execution_generation": 3,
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


def test_request_joins_waiting_reply(tmp_path: Path) -> None:
    async def main() -> None:
        stand, pauses, release = silence_stand(tmp_path)
        session = FakeSession()
        stand.start(session)
        done = finished("a")
        await stand.repo.save(done, NOW, arrival(done, NOW))
        stand.agent.enqueue(done)
        stand.open()
        await until(lambda: pauses == [EVENT_SILENCE_S])
        task = waiting("b")
        await stand.repo.save(task, NOW, arrival(task, NOW))
        stand.agent.on_task_change(task)
        await settle()
        release.set()
        await until(lambda: stand.repo.tasks["a"].delivered_at is not None)
        assert len(session.replies) == 1
        record = session.replies[0][0]
        assert record.startswith(EVENT_PROMPT)
        assert '"requests"' not in record
        assert '"events": [{"id": "1"' in record
        spoken = [event for event in session.events if event[0] in ("say", "reply")]
        assert spoken[0] == ("say", "Hermes просит разрешения.")
        assert spoken[1][0] == "reply"
        await stand.agent.stop_delegation()

    asyncio.run(main())


class RouteSorter:
    def __init__(self, script: dict[str, Sorted | DecisionFailure]) -> None:
        self.script = script
        self.seen: list[tuple[str, Ask]] = []
        self.states: list[dict[str, str]] = []

    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure:
        text = state["фраза пользователя"]
        self.seen.append((text, ask))
        self.states.append(state)
        return self.script.get(text, DecisionFailure("connection", 300))


WORK_TEXT = "Разбери последние коммиты voca и напиши, что сломано."
WORK = Sorted("reply", 0.9, 30, route="work", route_confidence=0.8)


ROUTED = Sorted(None, 0.0, 30, route="work", route_confidence=0.8)


def route_stand(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: dict[str, Sorted | DecisionFailure],
    *,
    action_silence_s: float = 0.0,
) -> tuple[Stand, RouteSorter, FakeSession, list[llm.ChatItem]]:
    sorter = RouteSorter(script)
    stand = Stand(
        tmp_path,
        action_silence_s=action_silence_s,
        sorter=sorter,
        route_threshold=0.6,
    )
    session = FakeSession()
    monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
    archived: list[llm.ChatItem] = []
    stand.agent.on_archive = archived.extend
    return stand, sorter, session, archived


def said(text: str, started: float = 100.0, stopped: float = 102.0) -> llm.ChatMessage:
    return llm.ChatMessage(
        role="user",
        content=[text],
        metrics={"started_speaking_at": started, "stopped_speaking_at": stopped},
    )


async def route_turn(agent: VocaAgent, message: llm.ChatMessage) -> bool:
    try:
        await agent.on_user_turn_completed(agent.chat_ctx.copy(), message)
    except StopResponse:
        return True
    return False


def routed_rows(stand: Stand) -> list[dict[str, object]]:
    found = [
        json.loads(line)
        for line in stand.events.read_text(encoding="utf-8").splitlines()
    ]
    return [row for row in found if row["kind"] == "routed"]


def test_route_work_delegates_without_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, _, session, archived = route_stand(
            tmp_path, monkeypatch, {WORK_TEXT: WORK}
        )
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        create_run = stand.backend.create_run

        async def launched(key: str, text: str) -> str:
            run_id = await create_run(key, text)
            session.events.append(("run", run_id))
            return run_id

        monkeypatch.setattr(stand.backend, "create_run", launched)
        ctx_before = llm.ChatContext.empty()
        ctx_before.add_message(role="user", content="Привет")
        ctx_before.add_message(role="assistant", content="Здравствуйте.")
        await stand.agent.update_chat_ctx(ctx_before)
        stand.put(Task("old", "Собери отчёт", TaskStatus.WAITING_APPROVAL, 1.0))
        message = said(WORK_TEXT)
        assert await route_turn(stand.agent, message)
        [key] = [key for key in stand.repo.tasks if key != "old"]
        assert key.startswith("route_")
        task = stand.repo.tasks[key]
        assert task.text == WORK_TEXT
        assert task.run_id == "run_1"
        sent = stand.backend.posts[0][1]
        assert task.input == sent
        assert sent.split("\n") == [
            WORK_TEXT,
            "",
            "Контекст разговора:",
            "Пользователь: Привет",
            "VOCA: Здравствуйте.",
            "",
            "Открытые поручения:",
            "- old — Собери отчёт — waiting_approval",
        ]
        assert session.events[0] == ("run", "run_1")
        assert session.events[1][0] == "say"
        assert session.events[1][1] in PHRASES
        assert session.calls[0][1:] == (True, False)
        items = stand.agent.chat_ctx.items
        assert items[-3] is message
        call, output = items[-2], items[-1]
        assert call.type == "function_call" and output.type == "function_call_output"
        assert (call.id, call.call_id, call.name) == (key, key, "delegate")
        assert json.loads(call.arguments) == {"task": WORK_TEXT}
        assert (output.id, output.call_id) == (f"{key}_output", key)
        assert json.loads(output.output) == {"id": key, "event": "submitted"}
        assert not output.is_error
        assert message.created_at < call.created_at < output.created_at
        assert archived == [message, call, output]
        [row] = routed_rows(stand)
        assert (row["action"], row["id"], row["text"], row["route_confidence"]) == (
            "delegated",
            key,
            WORK_TEXT,
            0.8,
        )
        assert stand.agent.route_said == session.events[1][1]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_work_starts_follow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, _, _, _ = route_stand(tmp_path, monkeypatch, {WORK_TEXT: WORK})
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        assert await route_turn(stand.agent, said(WORK_TEXT))
        await until(lambda: ("run_1", None) in stand.backend.follows)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_unavailable_says_failed_phrase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, _, session, archived = route_stand(
            tmp_path, monkeypatch, {WORK_TEXT: WORK}
        )
        stand.backend.created = [Rejected("429 rate_limit_exceeded")]
        assert await route_turn(stand.agent, said(WORK_TEXT))
        [key] = list(stand.repo.tasks)
        assert stand.repo.tasks[key].delivered_at is not None
        assert session.calls == [(FAILED_PHRASE, True, False)]
        output = stand.agent.chat_ctx.items[-1]
        assert output.type == "function_call_output"
        assert output.is_error
        assert json.loads(output.output) == {
            "id": key,
            "error": "Делегирование сейчас недоступно",
        }
        assert len(archived) == 3
        assert [(row["action"], row["id"]) for row in routed_rows(stand)] == [
            ("failed", key)
        ]
        assert stand.agent.in_tool == set()
        await stand.agent.stop_delegation()

    asyncio.run(main())


@pytest.mark.parametrize(
    "result",
    [
        Sorted("reply", 0.9, 30, route="work", route_confidence=0.5),
        Sorted("reply", 0.9, 30, route="quick", route_confidence=0.9),
        Sorted("reply", 0.9, 30),
    ],
)
def test_route_below_threshold_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: Sorted
) -> None:
    async def main() -> None:
        stand, _, session, archived = route_stand(
            tmp_path, monkeypatch, {WORK_TEXT: result}
        )
        assert not await route_turn(stand.agent, said(WORK_TEXT))
        assert stand.repo.tasks == {}
        assert session.calls == []
        assert archived == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_without_delegation_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, sorter, session, _ = route_stand(
            tmp_path, monkeypatch, {WORK_TEXT: WORK}
        )
        stand.agent.delegation = None
        assert not await route_turn(stand.agent, said(WORK_TEXT))
        assert sorter.seen == [(WORK_TEXT, "plain")]
        assert stand.repo.tasks == {}
        assert session.calls == []

    asyncio.run(main())


def test_route_sorter_failure_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, _, session, _ = route_stand(tmp_path, monkeypatch, {})
        assert not await route_turn(stand.agent, said(WORK_TEXT))
        assert stand.repo.tasks == {}
        assert session.calls == []
        assert not stand.events.exists() or routed_rows(stand) == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_from_screen_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, sorter, _, _ = route_stand(tmp_path, monkeypatch, {WORK_TEXT: WORK})
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]

        async def source() -> Any:
            yield stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[stt.SpeechData(language="ru", text=WORK_TEXT)],
            )

        async for _ in stand.agent._screen(source(), lambda: True):
            pass
        assert await route_turn(stand.agent, said(WORK_TEXT))
        assert sorter.seen == [(WORK_TEXT, "plain")]
        assert [task.text for task in stand.repo.tasks.values()] == [WORK_TEXT]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def fragment(text: str) -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="assistant", content="Здравствуйте.")
    ctx.add_message(
        role="user",
        content=text,
        metrics={"started_speaking_at": 98.0, "stopped_speaking_at": 100.0},
    )
    return ctx


def test_glued_reply_asks_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    glued = "Разбери последние коммиты voca и напиши, что сломано."
    head, tail = "Разбери последние коммиты voca", "и напиши, что сломано."

    async def main() -> None:
        stand, sorter, _, _ = route_stand(tmp_path, monkeypatch, {glued: ROUTED})
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        await stand.agent.update_chat_ctx(fragment(head))
        assert await route_turn(stand.agent, said(tail, 101.0, 103.0))
        assert sorter.seen == [(glued, "route")]
        [task] = stand.repo.tasks.values()
        assert task.text == glued
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_deferred_then_glued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head, tail = "Разбери последние коммиты voca", "и напиши, что сломано."
    glued = f"{head} {tail}"

    async def main() -> None:
        stand, sorter, session, archived = route_stand(
            tmp_path,
            monkeypatch,
            {head: WORK, glued: ROUTED},
            action_silence_s=0.01,
        )
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        user_state(stand.agent, "listening", "speaking")
        first = said(head, 98.0, 100.0)
        assert await route_turn(stand.agent, first)
        assert stand.repo.tasks == {}
        assert session.calls == []
        assert archived == []
        assert stand.agent.chat_ctx.items[-1] is first
        assert [(row["action"], row["id"]) for row in routed_rows(stand)] == [
            ("deferred", None)
        ]
        user_state(stand.agent, "speaking", "listening")
        second = said(tail, 101.0, 103.0)
        assert await route_turn(stand.agent, second)
        assert sorter.seen == [(head, "plain"), (glued, "route")]
        [task] = stand.repo.tasks.values()
        assert task.text == glued
        assert first not in stand.agent.chat_ctx.items
        assert stand.agent.chat_ctx.items[-3] is second
        assert second.text_content == glued
        assert [row["action"] for row in routed_rows(stand)] == [
            "deferred",
            "delegated",
        ]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_routed_reply_not_glued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    after = "Спасибо."

    async def main() -> None:
        stand, _, _, _ = route_stand(
            tmp_path,
            monkeypatch,
            {WORK_TEXT: WORK, after: Sorted("reply", 0.9, 30, route="talk")},
        )
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        assert await route_turn(stand.agent, said(WORK_TEXT, 98.0, 100.0))
        message = said(after, 100.5, 101.0)
        assert not await route_turn(stand.agent, message)
        assert message.content == [after]
        rows = [
            json.loads(line)
            for line in stand.events.read_text(encoding="utf-8").splitlines()
        ]
        assert [row for row in rows if row["kind"] == "glue"] == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_phrase_not_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = "Собери отчёт по логам сервера за неделю."

    async def main() -> None:
        stand, _, session, _ = route_stand(
            tmp_path, monkeypatch, {WORK_TEXT: WORK, other: WORK}
        )
        stand.backend.created = ["run_1", "run_2"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        stand.backend.runs["run_2"] = [RunState("run_2", TaskStatus.RUNNING)]
        for _ in range(5):
            assert await route_turn(stand.agent, said(WORK_TEXT))
            assert await route_turn(stand.agent, said(other))
        phrases = [call[0] for call in session.calls]
        assert len(phrases) == 10
        assert all(phrase in PHRASES for phrase in phrases)
        assert all(a != b for a, b in itertools.pairwise(phrases))
        await stand.agent.stop_delegation()

    asyncio.run(main())


async def ask(stand: Stand, task: Task, at: float = NOW) -> Event:
    await stand.repo.save(task, at, arrival(task, at))
    stand.put(task)
    return next(
        event
        for event in stand.repo.events.values()
        if event.tool_call_id == task.tool_call_id
        and event.request_id == (task.question or {}).get("request_id")
    )


def test_question_spoken_once(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a")
        event = await ask(stand, task)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert session.replies[0][0] == question_prompt(
            notification_view(event, task, NOW)
        )
        assert session.replies[0][1] == "none"
        assert stand.repo.events[("a", "question", "p1")].state == EventState.ARRIVED
        assert stand.repo.tasks["a"].delivered_at is None
        assert stand.agent.chat_ctx.get_by_id("delivery_a") is None
        stand.agent.on_task_change(task)
        await stand.agent.enqueue_undelivered()
        await settle()
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_spoken_question_recorded(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a1")
        await ask(stand, task)
        session = FakeSession(agent=stand.agent)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert stand.agent.last_question == ("a1", "p1")
        [item] = [
            item
            for item in stand.agent.chat_ctx.items
            if item.type == "message" and item.role == "assistant"
        ]
        assert item.extra[QUESTION_MARK] == ["a1", "p1"]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def reminded_rows(stand: Stand) -> list[dict[str, Any]]:
    return [
        row
        for row in (
            json.loads(line)
            for line in stand.events.read_text(encoding="utf-8").splitlines()
        )
        if row["kind"] == "question_reminded"
    ]


def test_question_reminded_once_after_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Который час?": answered("other")})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert not await route_turn(stand.agent, said("Который час?"))
        await until(lambda: len(reminded_rows(stand)) == 1)
        assert session.calls == [(AGAIN, True, False)]
        assert len(session.replies) == 1
        [row] = reminded_rows(stand)
        assert (row["id"], row["request_id"]) == ("a1", "p1")
        last = stand.agent.chat_ctx.items[-1]
        assert isinstance(last, llm.ChatMessage)
        assert last.text_content == AGAIN
        assert last.extra[QUESTION_MARK] == ["a1", "p1"]
        await settle()
        assert not await route_turn(stand.agent, said("Который час?"))
        await settle()
        assert len(session.calls) == 1
        assert len(reminded_rows(stand)) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_code_phrase_during_reminder_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter(
            {"Который час?": answered("other"), "Да": answered("answer", 0.95)}
        )
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        gate = asyncio.Event()
        session.gates = [gate]
        assert not await route_turn(stand.agent, said("Который час?"))
        await until(lambda: (AGAIN, True, False) in session.calls)
        stand.agent._say_code(
            cast(AgentSession[Any], session), "Hermes просит разрешения."
        )
        gate.set()
        await settle()
        assert reminded_rows(stand) == []
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert stand.backend.clarified == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_refused_answer_reminds_and_routes_repeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter(
            {
                "Давай итоги недели": answered("other", 0.6),
                "Итоги недели.": answered(),
            }
        )
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        stand.agent.reminded.add("p1")
        assert not await route_turn(stand.agent, said("Давай итоги недели"))
        await settle()
        assert reminded_rows(stand) == []
        with pytest.raises(ToolError, match=NOT_ANSWERABLE):
            await stand.agent.steer_task("итоги недели")
        ctx = stand.agent.chat_ctx.copy()
        ctx.add_message(role="assistant", content="Сейчас агент повторит вопрос.")
        await stand.agent.update_chat_ctx(ctx)
        await until(lambda: len(reminded_rows(stand)) == 1)
        assert session.calls == [(AGAIN, True, False)]
        assert await route_turn(stand.agent, said("Итоги недели."))
        assert ("Итоги недели.", "answer") in sorter.seen
        assert stand.backend.clarified == [("run_a1", "p1", "Итоги недели.")]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_refusal_during_pending_reminder_speaks_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Давай итоги недели": answered("other", 0.6)})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert not await route_turn(stand.agent, said("Давай итоги недели"))
        with pytest.raises(ToolError, match=NOT_ANSWERABLE):
            await stand.agent.steer_task("итоги недели")
        await until(lambda: len(reminded_rows(stand)) == 1)
        await settle()
        assert session.calls == [(AGAIN, True, False)]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reminder_waits_for_turn_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Который час?": answered("other")})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        replied = False

        async def sleep(_: float) -> None:
            nonlocal replied
            await asyncio.sleep(0)
            if not replied:
                replied = True
                stand.agent.on_agent_state(
                    AgentStateChangedEvent(old_state="listening", new_state="thinking")
                )
                session.events.append(("turn reply", "Сейчас 15:00."))
                stand.agent.on_agent_state(
                    AgentStateChangedEvent(old_state="thinking", new_state="listening")
                )

        stand.service.sleep = sleep
        assert not await route_turn(stand.agent, said("Который час?"))
        await until(lambda: len(reminded_rows(stand)) == 1)
        spoken = [event for event in session.events if event[0] != "idle"]
        assert spoken.index(("turn reply", "Сейчас 15:00.")) < spoken.index(
            ("say", AGAIN)
        )
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_question_not_reminded_after_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий": answered()})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert await route_turn(stand.agent, said("Синий"))
        assert stand.backend.clarified == [("run_a1", "p1", "Синий")]
        stand.agent.on_task_change(task)
        await settle()
        assert len(session.replies) == 1
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reopened_question_spoken_again(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a")
        event = await ask(stand, task)
        key = ("a", "question", "p1")
        session = FakeSession()
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        away = stand.put(replace(task, status=TaskStatus.UNKNOWN, question=None))
        stand.repo.events[key] = replace(
            event, state=EventState.CLOSED, closed_reason="resolved"
        )
        stand.agent.on_task_change(away)
        await settle()
        stand.put(task)
        stand.repo.events[key] = event
        stand.agent.on_task_change(task)
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert len(session.replies) == 2
        assert session.replies[1][0] == session.replies[0][0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_questions_spoken_in_order(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        second = asking("b", created_at=2.0)
        await ask(stand, second, at=NOW)
        first = asking("a")
        await ask(stand, first, at=NOW - 1)
        session = FakeSession()
        stand.start(session)
        stand.agent.on_task_change(second)
        stand.agent.on_task_change(first)
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert len(session.replies) == 2
        assert all(reply.startswith(QUESTION_PROMPT) for reply, _, _ in session.replies)
        assert '"task": "a"' in session.replies[0][0]
        assert '"task": "b"' in session.replies[1][0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_question_after_result(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a")
        await ask(stand, task)
        session = FakeSession()
        stand.start(session)
        stand.agent.enqueue(stand.put(finished("r")))
        stand.agent.on_task_change(task)
        await settle()
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert session.replies[0][0].startswith(EVENT_PROMPT)
        assert session.replies[1][0].startswith(QUESTION_PROMPT)
        assert stand.repo.tasks["r"].delivered_at is not None
        assert stand.repo.tasks["a"].delivered_at is None
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_interrupted_question_repeated(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a")
        await ask(stand, task)
        session = FakeSession(interrupts=[True, False])
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await until(lambda: len(session.replies) == 2)
        await settle()
        assert len(session.replies) == 2
        assert all(reply.startswith(QUESTION_PROMPT) for reply, _, _ in session.replies)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_answered_question_skipped(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        task = asking("a")
        await ask(stand, task)
        assert stand.agent.delegation is not None
        answered = await stand.agent.delegation.steer("a", "синий")
        assert answered is not None
        stand.agent.replied_questions.add(str(answered.get("request_id")))
        session = FakeSession()
        stand.start(session)
        stand.agent.on_task_change(task)
        stand.open()
        await settle()
        assert session.replies == []
        assert stand.backend.clarified == [("run_a", "p1", "синий")]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_changed_question_skipped(tmp_path: Path) -> None:
    async def main() -> None:
        stand = Stand(tmp_path)
        await ask(stand, asking("a"))
        changed = asking("a", request_id="p2")
        event = await ask(stand, changed)
        session = FakeSession()
        stand.start(session)
        stand.agent.on_task_change(changed)
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert [reply for reply, _, _ in session.replies] == [
            question_prompt(notification_view(event, changed, NOW))
        ]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_route_work_while_answering_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Перепиши его под новый код."

    async def main() -> None:
        stand, _, session, _ = route_stand(
            tmp_path,
            monkeypatch,
            {text: Sorted("reply", 0.9, 30, route="work", route_confidence=0.9)},
        )
        stand.put(asking("a1"))
        assert not await route_turn(stand.agent, said(text))
        assert list(stand.repo.tasks) == ["a1"]
        assert session.calls == []
        [row] = routed_rows(stand)
        assert (row["action"], row["id"], row["text"], row["route_confidence"]) == (
            "steer",
            None,
            text,
            0.9,
        )

    asyncio.run(main())


def answer_stand(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sorter: RouteSorter | None = None,
) -> tuple[Stand, FakeSession, list[tuple[str, str]], list[llm.ChatItem]]:
    stand = Stand(tmp_path)
    if sorter is not None:
        stand.agent.sorter = sorter
        stand.agent.sorter_prompt = DecisionConfig().sorter_prompt()
        stand.agent.answer_threshold = DecisionConfig().answer_threshold
        stand.agent.answer_check_low = DecisionConfig().answer_check_low
    session = FakeSession()
    monkeypatch.setattr(VocaAgent, "session", property(lambda _: session))
    archived: list[llm.ChatItem] = []
    stand.agent.on_archive = archived.extend
    steered: list[tuple[str, str]] = []
    steer = stand.service.steer

    async def recording(
        key: str, text: str, request_id: str | None = None
    ) -> dict[str, Any] | None:
        steered.append((key, text))
        return await steer(key, text, request_id)

    monkeypatch.setattr(stand.service, "steer", recording)
    return stand, session, steered, archived


async def hear(stand: Stand, task: Task) -> Task:
    stand.put(task)
    ctx = stand.agent.chat_ctx.copy()
    request_id = str((task.question or {}).get("request_id"))
    ctx.add_message(
        role="assistant",
        content="Hermes спрашивает о цвете.",
        extra={QUESTION_MARK: [task.tool_call_id, request_id]},
    )
    await stand.agent.update_chat_ctx(ctx)
    stand.agent.last_question = (task.tool_call_id, request_id)
    return task


def test_answer_goes_to_clarify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий.": answered()})
        stand, session, steered, archived = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        message = said("Синий.")
        assert await route_turn(stand.agent, message)
        assert sorter.seen == [("Синий.", "plain"), ("Синий.", "answer")]
        assert sorter.states[1]["последняя фраза агента"] == (
            "Какой цвет выбрать: красный или синий? Варианты: красный, синий."
        )
        [row] = [row for row in sorter_rows(stand) if row["ask"] == "answer"]
        assert (row["answer"], row["answer_confidence"]) == ("answer", 0.9)
        assert steered == [("a1", "Синий.")]
        assert stand.backend.clarified == [("run_a1", "p1", "Синий.")]
        assert session.calls == [(ANSWER_PHRASE, True, False)]
        assert session.replies == []
        assert "p1" in stand.agent.replied_questions
        [row] = routed_rows(stand)
        assert (row["action"], row["id"], row["text"]) == ("answered", "a1", "Синий.")
        calls = [
            item for item in stand.agent.chat_ctx.items if item.type == "function_call"
        ]
        assert [call.name for call in calls] == ["steer_task"]
        user, call, output = archived
        assert user is message
        assert isinstance(call, llm.FunctionCall)
        assert isinstance(output, llm.FunctionCallOutput)
        assert call.name == output.name == "steer_task"
        assert call.call_id == output.call_id
        assert json.loads(call.arguments) == {"text": "Синий.", "id": "a1"}
        assert json.loads(output.output) == {
            "id": "a1",
            "event": "answered",
            "accepted": True,
        }
        ids = {item.id for item in stand.agent.chat_ctx.items}
        assert message.id in ids
        assert output.id in ids

    asyncio.run(main())


def answered(choice: Answer = "answer", confidence: float = 0.9) -> Sorted:
    return Sorted(None, 0.0, 30, answer=choice, answer_confidence=confidence)


def sorter_rows(stand: Stand) -> list[dict[str, Any]]:
    found = [
        json.loads(line)
        for line in stand.events.read_text(encoding="utf-8").splitlines()
    ]
    return [row for row in found if row["kind"] == "sorter"]


def test_free_answer_goes_to_clarify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Давай зелёный": answered()})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Давай зелёный"))
        assert steered == [("a1", "Давай зелёный")]
        assert stand.backend.clarified == [("run_a1", "p1", "Давай зелёный")]
        assert session.calls == [(ANSWER_PHRASE, True, False)]

    asyncio.run(main())


def test_long_reply_asks_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Удали его, а потом прогони тесты"

    async def main() -> None:
        sorter = RouteSorter({text: answered()})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said(text))
        assert (text, "answer") in sorter.seen
        assert stand.backend.clarified == [("run_a1", "p1", text)]

    asyncio.run(main())


AGAIN = (
    "Hermes спрашивает: Какой цвет выбрать: красный или синий? "
    "Варианты: красный, синий."
)


def test_question_about_question_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Почему синий?": answered("ask")})
        stand, session, steered, archived = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        message = said("Почему синий?")
        assert await route_turn(stand.agent, message)
        assert ("Почему синий?", "answer") in sorter.seen
        assert steered == []
        assert stand.backend.clarified == []
        spoken = f"Hermes не пояснил причину. {AGAIN}"
        assert session.calls == [(spoken, True, False)]
        assert stand.repo.tasks["a1"].status == TaskStatus.WAITING_ANSWER
        [row] = routed_rows(stand)
        assert (row["action"], row["id"], row["text"]) == (
            "explained",
            "a1",
            "Почему синий?",
        )
        user, reply = archived
        assert user is message
        assert isinstance(reply, llm.ChatMessage)
        assert reply.role == "assistant"
        assert reply.text_content == spoken
        assert reply.extra[QUESTION_MARK] == ["a1", "p1"]
        ids = {item.id for item in stand.agent.chat_ctx.items}
        assert {message.id, reply.id} <= ids
        [ctx] = session.llm.seen
        system = ctx.items[0]
        assert isinstance(system, llm.ChatMessage)
        assert system.role == "system"
        assert (system.text_content or "").startswith(
            "Hermes, выполняя поручение пользователя"
        )

    asyncio.run(main())


def test_question_explain_failure_says_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Почему синий?": answered("ask")})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = FakeLLM(error=RuntimeError("down"))
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Почему синий?"))
        [(spoken, _, _)] = session.calls
        assert spoken.startswith(QUESTION_UNKNOWN)
        assert spoken.endswith(AGAIN)
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_answer_gate_failure_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий.": DecisionFailure("timeout", 300)})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Синий."))
        assert ("Синий.", "answer") in sorter.seen
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_answer_below_threshold_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий.": answered("answer", 0.3)})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Синий."))
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_answer_without_gate_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Синий."))
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_other_reply_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Как дела?": answered("other")})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Как дела?"))
        assert ("Как дела?", "answer") in sorter.seen
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_answer_goes_to_last_spoken_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий": answered()})
        stand, _, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        stand.put(asking("a1"))
        await hear(stand, asking("b1", created_at=2.0))
        assert await route_turn(stand.agent, said("Синий"))
        assert steered == [("b1", "Синий")]
        assert stand.backend.clarified == [("run_b1", "p1", "Синий")]

    asyncio.run(main())


def check_rows(stand: Stand) -> list[dict[str, Any]]:
    return [
        row
        for row in (
            json.loads(line)
            for line in stand.events.read_text(encoding="utf-8").splitlines()
        )
        if row["kind"] == "answer_check"
    ]


def test_band_checked_answer_goes_to_clarify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Назови его итоги": answered("answer", 0.55)})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = FakeLLM('{"choice": "answer"}')
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Назови его итоги"))
        assert stand.backend.clarified == [("run_a1", "p1", "Назови его итоги")]
        [ctx] = session.llm.seen
        system = ctx.items[0]
        assert isinstance(system, llm.ChatMessage)
        assert (system.text_content or "").startswith(ANSWER_CHECK_PROMPT)
        user = ctx.items[1]
        assert isinstance(user, llm.ChatMessage)
        assert user.text_content == "Назови его итоги"
        [row] = check_rows(stand)
        assert (row["gate_confidence"], row["verdict"], row["reason"]) == (
            0.55,
            "answer",
            None,
        )
        assert isinstance(row["ms"], int)

    asyncio.run(main())


def test_band_checked_ask_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Зачем?": answered("answer", 0.5)})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = FakeLLM('{"choice": "ask"}')
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Зачем?"))
        assert stand.backend.clarified == []
        [row] = routed_rows(stand)
        assert row["action"] == "explained"

    asyncio.run(main())


@pytest.mark.parametrize(
    ("fake", "reason"),
    [
        (FakeLLM('{"choice": "other"}'), None),
        (FakeLLM("Да, это ответ."), "unparsed"),
        (FakeLLM('```json\n{"choice": "answer"}\n```'), "unparsed"),
        (FakeLLM(error=TimeoutError()), "timeout"),
        (FakeLLM(error=RuntimeError("down")), "error"),
    ],
)
def test_band_check_not_answer_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: FakeLLM, reason: str | None
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Назови его итоги": answered("answer", 0.55)})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = fake
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Назови его итоги"))
        assert steered == []
        assert stand.backend.clarified == []
        [row] = check_rows(stand)
        assert (row["verdict"], row["reason"]) == ("other", reason)

    asyncio.run(main())


class ChangingLLM(FakeLLM):
    def __init__(self, stand: Stand) -> None:
        super().__init__('{"choice": "answer"}')
        self.stand = stand

    def chat(self, *, chat_ctx: llm.ChatContext, **kwargs: Any) -> Any:
        self.stand.put(asking("a1", request_id="p2"))
        return super().chat(chat_ctx=chat_ctx, **kwargs)


def test_question_changed_during_check_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Назови его итоги": answered("answer", 0.55)})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = ChangingLLM(stand)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Назови его итоги"))
        assert steered == []
        assert stand.backend.clarified == []

    asyncio.run(main())


class ChangingSorter(RouteSorter):
    def __init__(self, stand: Stand, script: dict[str, Sorted | DecisionFailure]):
        super().__init__(script)
        self.stand = stand

    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure:
        if ask == "answer":
            self.stand.put(asking("a1", request_id="p2"))
        return await super().sort(state, ask)


def test_stale_answer_never_clarifies_new_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch)
        sorter = ChangingSorter(stand, {"Синий": answered()})
        stand.agent.sorter = sorter
        stand.agent.sorter_prompt = DecisionConfig().sorter_prompt()
        stand.agent.answer_threshold = DecisionConfig().answer_threshold
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Синий"))
        assert steered == [("a1", "Синий")]
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_refusal_does_not_repeat_unheard_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch)
        session.agent = stand.agent
        task = asking("a1")
        await ask(stand, task)
        stand.start(session)
        stand.agent.on_task_change(task)
        await settle()
        with pytest.raises(ToolError, match=NOT_ANSWERABLE):
            await stand.agent.steer_task("синий")
        await settle()
        stand.open()
        await until(lambda: len(session.replies) == 1)
        await settle()
        assert session.calls == []
        assert len(session.replies) == 1
        assert reminded_rows(stand) == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_check_only_in_band(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        sorter = RouteSorter(
            {
                "Синий": answered("answer", 0.9),
                "Что-то": answered("answer", 0.25),
                "Который час?": answered("other", 0.6),
            }
        )
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        session.llm = FakeLLM('{"choice": "answer"}')
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Что-то"))
        assert not await route_turn(stand.agent, said("Который час?"))
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Синий"))
        assert session.llm.seen == []
        assert check_rows(stand) == []
        assert stand.backend.clarified == [("run_a1", "p1", "Синий")]

    asyncio.run(main())


def test_unspoken_question_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий": answered()})
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        stand.put(asking("a1"))
        assert not await route_turn(stand.agent, said("Синий"))
        assert ("Синий", "answer") not in sorter.seen
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_reply_after_model_turn_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter(
            {"Который час?": answered("other"), "Да": answered("answer", 0.95)}
        )
        stand, session, steered, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert not await route_turn(stand.agent, said("Который час?"))
        ctx = stand.agent.chat_ctx.copy()
        ctx.add_message(role="assistant", content="Сейчас 15:00. Поставить будильник?")
        await stand.agent.update_chat_ctx(ctx)
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert steered == []
        assert stand.backend.clarified == []
        assert session.calls == []

    asyncio.run(main())


def test_reply_after_code_phrase_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Да": answered("answer", 0.95)})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        stand.agent.say_filler(cast(AgentSession[Any], session), "time", "Секунду.")
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_reply_after_refusal_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Да": answered("answer", 0.95)})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        stand.agent.on_component_error("llm")
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert stand.backend.clarified == []

    asyncio.run(main())


async def stand_sequence(
    stand: Stand, sorter: RouteSorter, session: FakeSession
) -> None:
    session.agent = stand.agent
    task = asking("a1")
    await ask(stand, task)
    stand.start(session)
    stand.agent.on_task_change(task)
    stand.open()
    await until(lambda: len(session.replies) == 1)
    await settle()
    assert await route_turn(stand.agent, said("Почему синий?"))
    assert not await route_turn(stand.agent, said("Который час?"))
    stand.agent.on_component_error("llm")
    await until(lambda: len(reminded_rows(stand)) == 1)
    await settle()
    assert ("Почему синий?", "answer") in sorter.seen
    assert ("Который час?", "answer") in sorter.seen


STAND_SCRIPT: dict[str, Sorted | DecisionFailure] = {
    "Почему синий?": answered("ask", 0.788),
    "Который час?": answered("other", 0.616),
    "Синий.": answered("answer", 0.95),
}


def test_answer_after_reminder_and_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter(STAND_SCRIPT)
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await stand_sequence(stand, sorter, session)
        assert await route_turn(stand.agent, said("Синий."))
        assert stand.backend.clarified == [("run_a1", "p1", "Синий.")]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_answer_after_reconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter(STAND_SCRIPT)
        stand, session, _, _ = answer_stand(tmp_path / "old", monkeypatch, sorter)
        await stand_sequence(stand, sorter, session)
        await stand.agent.stop_delegation()
        restored = llm.ChatContext.from_dict(
            stand.agent.chat_ctx.to_dict(
                exclude_function_call=False,
                exclude_timestamp=False,
                exclude_config_update=True,
            )
        )
        again = Stand(tmp_path / "new", chat_ctx=restored)
        again.repo = stand.repo
        again.backend = stand.backend
        again.service.repo = stand.repo
        again.service.backend = stand.backend
        again.agent.sorter = sorter
        again.agent.answer_threshold = DecisionConfig().answer_threshold
        again.agent._chat_ctx.insert(llm.AgentConfigUpdate(instructions="Агент."))
        assert again.agent.chat_ctx.items[-1].type == "agent_config_update"
        assert again.agent.last_question is None
        assert await route_turn(again.agent, said("Синий."))
        assert stand.backend.clarified == [("run_a1", "p1", "Синий.")]

    asyncio.run(main())


def test_reconnect_after_other_reply_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Да": answered("answer", 0.95)})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        ctx = stand.agent.chat_ctx.copy()
        ctx.add_message(role="assistant", content="Сейчас 15:00. Поставить будильник?")
        await stand.agent.update_chat_ctx(ctx)
        stand.agent.last_question = None
        assert not await route_turn(stand.agent, said("Да"))
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_reply_after_delegate_phrase_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Да": answered("answer", 0.95)})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        stand.backend.created = ["run_1"]
        stand.backend.runs["run_1"] = [RunState("run_1", TaskStatus.RUNNING)]
        stand.agent.speaker = cast(AgentSession[Any], session)
        await asyncio.wait_for(stand.agent.delegate(ctx("call-1"), "сделай"), 1)
        assert session.calls == [
            ("Поручил Hermes: «сделай». Сообщу результат.", True, False)
        ]
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert stand.backend.clarified == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_reply_after_function_call_not_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Да": answered("answer", 0.95)})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        ctx = stand.agent.chat_ctx.copy()
        ctx.insert(
            [
                llm.FunctionCall(call_id="c1", name="list_tasks", arguments="{}"),
                llm.FunctionCallOutput(
                    call_id="c1", name="list_tasks", output="{}", is_error=False
                ),
            ]
        )
        await stand.agent.update_chat_ctx(ctx)
        assert stand.agent.chat_ctx.items[-1].type == "function_call_output"
        assert not await route_turn(stand.agent, said("Да"))
        assert ("Да", "answer") not in sorter.seen
        assert stand.backend.clarified == []

    asyncio.run(main())


def test_answer_after_config_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий": answered()})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        ctx = stand.agent.chat_ctx.copy()
        ctx.insert(llm.AgentConfigUpdate(instructions="Агент."))
        await stand.agent.update_chat_ctx(ctx)
        assert stand.agent.chat_ctx.items[-1].type == "agent_config_update"
        assert await route_turn(stand.agent, said("Синий"))
        assert stand.backend.clarified == [("run_a1", "p1", "Синий")]

    asyncio.run(main())


def test_reminder_needs_heard_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Который час?": answered("other")})
        stand, session, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        stand.agent.speaker = cast(AgentSession[Any], session)
        stand.put(asking("a1"))
        assert not await route_turn(stand.agent, said("Который час?"))
        await settle()
        assert stand.agent.reminded == set()
        assert reminded_rows(stand) == []
        assert session.calls == []

    asyncio.run(main())


def test_failed_answer_goes_to_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        sorter = RouteSorter({"Синий": answered()})
        stand, session, steered, archived = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        stand.backend.clarify_error = NotSteerable("409")
        assert not await route_turn(stand.agent, said("Синий"))
        assert steered == [("a1", "Синий")]
        assert session.calls == []
        assert archived == []
        assert routed_rows(stand) == []

    asyncio.run(main())


def test_answered_turn_skips_route_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def main() -> None:
        stand, sorter, session, _ = route_stand(
            tmp_path,
            monkeypatch,
            {
                "Синий": Sorted(
                    "reply",
                    0.9,
                    30,
                    route="work",
                    route_confidence=0.9,
                    answer="answer",
                    answer_confidence=0.9,
                )
            },
        )
        stand.agent.answer_threshold = DecisionConfig().answer_threshold
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Синий"))
        assert all(ask != "route" for _, ask in sorter.seen)
        assert stand.backend.clarified == [("run_a1", "p1", "Синий")]
        assert session.calls == [(ANSWER_PHRASE, True, False)]
        assert [row["action"] for row in routed_rows(stand)] == ["answered"]

    asyncio.run(main())


def test_noise_kept_while_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    noise = Sorted("noise", 0.9, 30, answer="answer", answer_confidence=0.9)

    async def main() -> None:
        sorter = RouteSorter({"Второй.": noise})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        assert await route_turn(stand.agent, said("Второй."))
        assert ("Второй.", "answer") in sorter.seen
        assert stand.backend.clarified == [("run_a1", "p1", "Второй.")]

    asyncio.run(main())


def test_noise_not_answer_dropped_while_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    noise = Sorted("noise", 0.9, 30)

    async def main() -> None:
        sorter = RouteSorter({"Угу.": noise})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        await hear(stand, asking("a1"))
        stand.agent.asked[7] = ("a1", "p1")
        assert await route_turn(stand.agent, said("Угу."))
        assert ("Угу.", "answer") in sorter.seen
        assert stand.backend.clarified == []
        assert stand.agent.reminded == set()
        assert stand.agent.queued == set()

    asyncio.run(main())


def test_noise_dropped_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    noise = Sorted("noise", 0.9, 30)

    async def main() -> None:
        sorter = RouteSorter({"Второй.": noise})
        stand, _, _, _ = answer_stand(tmp_path, monkeypatch, sorter)
        assert await route_turn(stand.agent, said("Второй."))
        assert sorter.seen == [("Второй.", "plain")]

    asyncio.run(main())
