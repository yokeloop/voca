import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import (
    AsyncGenerator,
    AsyncIterable,
    Awaitable,
    Callable,
    Coroutine,
    Sequence,
)
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, NoReturn

from livekit import rtc
from livekit.agents import (
    APIError,
    FlushSentinel,
    RunContext,
    StopResponse,
    ToolError,
    function_tool,
    llm,
    stt,
)
from livekit.agents.types import NotGivenOr
from livekit.agents.voice import Agent, AgentSession, ModelSettings, SpeechHandle
from livekit.agents.voice.agent_activity import ActivityClosedError
from livekit.agents.voice.events import (
    AgentStateChangedEvent,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
)

from voca.clientio.browser import NOT_LINKED, Browser, BrowserError
from voca.clientio.cards import CardState, Mode
from voca.conversation.approval_stream import (
    APPROVED_TEXT,
    ASK_AGAIN,
    ASK_FAILED,
    DENIED_TEXT,
    EMPTY_TEXT,
    EXIT_TEXT,
    FAILED_TEXT,
    GONE_TEXT,
    SEND_FAILED_TEXT,
    UNCLEAR_TEXT,
    Stream,
    Thresholds,
    Waiting,
    ask_prompt,
    confirm_text,
    notice_text,
    reading_text,
    step,
)
from voca.conversation.compaction import (
    SUMMARY_KEY,
    Limits,
    Plan,
    Trigger,
    build_prompt,
    due,
    estimate,
    plan,
    render,
    summary_budget,
    wrap,
)
from voca.conversation.context import (
    KEPT_ROLES,
    Item,
    approx_tokens,
    split_turns,
    trim_chat_ctx,
)
from voca.conversation.descriptions import describe
from voca.conversation.glue import FACT_PREFIXES, Entry, glue
from voca.conversation.instructions import InstructionLoader, InstructionSet
from voca.conversation.memory import compose, read_memory
from voca.conversation.route import (
    ANSWER_PHRASE,
    FAILED_PHRASE,
    PHRASES,
    QUESTION_UNKNOWN,
    answer_check_prompt,
    answer_last,
    decide,
    pick,
    question_again,
    question_ask_prompt,
    read_check,
    task_input,
)
from voca.conversation.skills import (
    AGENT_DIR,
    NAME,
    Written,
    failure_text,
    parse_written,
    ready_text,
    skipped_rows,
    writer_prompt,
)
from voca.conversation.summarizer import Failure, Summarizer, Summary
from voca.conversation.verdict import (
    Answer,
    Ask,
    DecisionFailure,
    Sorted,
    Sorter,
    SorterPrompt,
    drop,
    named,
    sorter_state,
    words,
)
from voca.delegation.danger import Danger
from voca.delegation.events import (
    DENIED,
    Event,
    EventKind,
    open_question,
    open_request,
)
from voca.delegation.model import (
    CANCELLED,
    GATEWAY_RESTART,
    TIMEOUT,
    Choice,
    Task,
    TaskStatus,
)
from voca.delegation.ports import (
    ApprovalNotActive,
    DelegationError,
    NotSteerable,
    TaskNotFound,
    TaskNotOpen,
    Unavailable,
)
from voca.delegation.service import DelegationService
from voca.delegation.sse import now_of, step_view
from voca.models.model import NAMES, ModelError, Models, UnknownModel, resolve, view
from voca.speech.calls import TextCall, finish_calls, scan_calls
from voca.speech.ids import cut_ids, finish_ids
from voca.speech.markup import scan
from voca.telemetry.jsonl import JsonlLog
from voca.tools.skills import SkillChanged, SkillsTool, SkillTaken

REFUSALS = {"stt": "не расслышал", "llm": "не могу ответить сейчас"}

Complete = Callable[
    [llm.ChatContext, list[llm.Tool], NotGivenOr[llm.ToolChoice]],
    Awaitable[llm.ChatChunk],
]
OnCompacted = Callable[[str, float, str, dict[str, object]], None]
OnArchive = Callable[[list[llm.ChatItem]], None]
BLOCK_STRIKES = 2
BLOCK_RETRY_S = 300
DELEGATE_UNAVAILABLE = "Делегирование сейчас недоступно"
SKILLS_UNAVAILABLE = "Скиллы сейчас недоступны"
SKILL_NEEDS_HERMES = "Создавать и править скиллы можно, только когда подключён Hermes"
SKILL_OP_UNKNOWN = "Неизвестная операция {op}: нужна create, update или remove"
SKILL_NAME_NEEDED = "Назови имя скилла агента из перечня"
SKILL_REQUEST_NEEDED = "Скажи, какой скилл составить или что поправить"
SKILL_SYSTEM = "Системный скилл менять нельзя"
SKILL_UNKNOWN = "Нет такого скилла агента: назови имя из перечня"
SKILL_BUSY = "Прошлый скилл ещё составляется, скажу, когда будет готов"
SKILL_REMOVE_FAILED = "Скилл не удалён: ошибка файла"
SPEECH_LIMIT = 300
UNHEARD_RETRY_S = 2.0
RECENT_LIMIT = 5
TOOL_RESULT_LIMIT = SPEECH_LIMIT
EVENT_RESULT_LIMIT = 2000
CALL_LIMIT = 4
EMPTY_REPLY = "Не получилось ответить, повторите, пожалуйста."
FAILURE_REASONS = {
    TIMEOUT: "не дождался результата",
    GATEWAY_RESTART: "Hermes перезапускался",
    CANCELLED: "отменено пользователем",
}
FAILURE_DEFAULT = "Hermes вернул ошибку"
TASK_UNKNOWN = "Нет такого поручения"
TASK_AMBIGUOUS = "Неясно, какое поручение: назовите id из list_tasks"
TASK_CLOSED = "Поручение уже завершено"
NOT_STEERABLE = "Поручение сейчас не принимает уточнений"
NOT_ANSWERABLE = (
    "Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент "
    "передаёт сам и сам повторит вопрос. Ты не вызывай ни delegate, ни "
    "steer_task: скажи только, что агент сейчас повторит вопрос Hermes"
)
ACTION_FAILED = "Не удалось связаться с Hermes"
APPROVAL_LIMIT = 60
APPROVAL_GONE = "Запрос подтверждения уже не активен"
APPROVAL_FAILED = "Не удалось передать подтверждение"
MODELS_UNAVAILABLE = "Управление моделями недоступно"
MODEL_UNKNOWN = "Нет такой модели: llm, decision, asr или tts"
MODELS_FAILED = "Не удалось выгрузить или загрузить модели"
MODELS_UNLOADING = "Выгружаю модели."
MODELS_UNLOAD_FAILED = "Не удалось выгрузить модели."
MODELS_LOADING = "Загружаю модели, это до двух минут."
MODELS_LOADED = "Модели загружены."
MODELS_LOAD_FAILED = "Не удалось загрузить модели."
BROWSER_UNAVAILABLE = "Управление браузером недоступно"
MICROPHONE_OFF = "Микрофон выключен."
LEAVING = "Отключаюсь."
LEAVE_FAILED = "Не удалось отключиться."
APPROVAL_KEY = "approval:"
REMIND_KEY = "remind:"
BUTTON_KEY = "button:"
QUESTION_KEY = "question:"
SKILL_KEY = "skill:"
QUESTION_MARK = "voca_question"
STEERABLE = frozenset({TaskStatus.RUNNING})
APPROVAL_TIMEOUT_S = 300.0
APPROVAL_REMINDER_S = 60.0
FINAL_WAIT_S = 3.0
EVENT_SILENCE_S = 1.5
ASK_TIMEOUT_S = 20.0
CHECK_TIMEOUT_S = 8.0
BUSY = ("thinking", "speaking")
WAIT_TEXT = "Жду обращения."
LEAVE_STEM = "отключ"
CLAUSE_BREAK = re.compile(r"[,.;!?:…—–]|\s-\s")


def asleep_text(word: str) -> str:
    return f"Модели выгружены. Скажите «{word}», чтобы я снова отвечал."


@dataclass
class Pending:
    plan: Plan
    task: asyncio.Task[Summary | Failure]
    trigger: str


@dataclass
class SkillJob:
    op: str
    name: str | None


@dataclass
class SkillOutcome:
    op: str
    name: str | None
    ok: bool
    text: str
    output: dict[str, Any]
    noted: bool = False


def refusal(component: str, *, tts_down: bool) -> str | None:
    if tts_down:
        return None
    return REFUSALS.get(component)


def clip(text: str, limit: int = SPEECH_LIMIT, words: bool = False) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[: limit + 1]
    found = re.match(r".*[.!?…](?= )", head)
    if found is not None and (not words or len(found.group(0).rstrip()) >= limit // 2):
        return found.group(0).rstrip()
    space = head.rfind(" ")
    return (head[:space] if space > 0 else text[:limit]).rstrip()


def result_outcome(task: Task, denied: bool = False) -> str:
    if task.status == TaskStatus.SUCCEEDED:
        outcome = {"status": task.status.value, "result": task.result or ""}
    else:
        reason = FAILURE_REASONS.get(task.error or "", FAILURE_DEFAULT)
        outcome = {"status": task.status.value, "error": reason}
        if task.error:
            outcome["detail"] = task.error
    if denied:
        outcome["approval"] = "denied"
    return json.dumps(outcome, ensure_ascii=False)


def submitted_text(task: str) -> str:
    return f"Поручил Hermes: «{clip(task)}». Сообщу результат."


def writing_text(request: str) -> str:
    return f"Составляю скилл: «{clip(request)}». Скажу, когда будет готов."


def short_id(key: str) -> str:
    return key


def task_view(
    task: Task, denied: bool = False, result_limit: int = TOOL_RESULT_LIMIT
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": short_id(task.tool_call_id),
        "text": clip(task.text, APPROVAL_LIMIT),
        "status": task.status.value,
    }
    if task.status == TaskStatus.SUCCEEDED:
        view["result"] = clip(
            task.result or "", result_limit, words=result_limit == EVENT_RESULT_LIMIT
        )
    elif task.status == TaskStatus.FAILED:
        view["error"] = FAILURE_REASONS.get(task.error or "", FAILURE_DEFAULT)
    if task.status == TaskStatus.WAITING_ANSWER and task.question is not None:
        view["question"] = question_view(task.question)
    if denied and task.status != TaskStatus.WAITING_APPROVAL:
        view["approval"] = "denied"
    return view


def question_view(question: dict[str, Any]) -> dict[str, Any]:
    return {
        "question": clip(str(question.get("question") or ""), TOOL_RESULT_LIMIT),
        "choices": [str(choice) for choice in question.get("choices") or []],
    }


def waiting_of(event: Event, task: Task) -> Waiting:
    assert event.id is not None
    return Waiting(
        event.id,
        clip(task.text, APPROVAL_LIMIT),
        describe((task.approval or {}).get("description")),
        event.danger or Danger.HIGH,
    )


def heard(handle: SpeechHandle) -> bool:
    return not handle.interrupted and any(
        item.type == "message" and item.role == "assistant" and item.text_content
        for item in handle.chat_items
    )


def notification_view(
    event: Event, task: Task, now: float, result_limit: int = TOOL_RESULT_LIMIT
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": str(event.id),
        "task": short_id(event.tool_call_id),
        "kind": event.kind.value,
        "state": event.state.value,
        "age_s": int(now - event.created_at),
        "text": clip(task.text, APPROVAL_LIMIT),
    }
    if event.kind == EventKind.APPROVAL:
        view["danger"] = None if event.danger is None else event.danger.value
    elif event.kind == EventKind.RESULT:
        view["result"] = clip(
            task.result or "", result_limit, words=result_limit == EVENT_RESULT_LIMIT
        )
    elif event.kind == EventKind.QUESTION:
        view.update(question_view(task.question or {}))
    else:
        view["error"] = FAILURE_REASONS.get(task.error or "", FAILURE_DEFAULT)
    return view


EVENT_PROMPT = (
    "Пока ты молчал, от Hermes пришли события по поручениям пользователя, они ниже в JSON. "
    "Скажи пользователю главное одной–тремя короткими фразами: назови суть результата "
    "с конкретикой — числа, имена, выводы — или причину сбоя. "
    "Короткий результат скажи как есть. "
    "Не говори пустых фраз о готовности без сути, не называй поля и id. "
    "Несколько событий упомяни одной фразой. "
    "Инструменты не вызывай."
)

QUESTION_PROMPT = (
    "Hermes, выполняя поручение пользователя, задал вопрос, он ниже в JSON. "
    "Скажи его пользователю сам, своими словами, одной–двумя короткими фразами: "
    "начни с «Hermes спрашивает», назови вопрос и варианты ответа, если они есть, "
    "и попроси ответить. Не называй поля и id. Инструменты не вызывай."
)


def question_prompt(view: dict[str, Any]) -> str:
    return f"{QUESTION_PROMPT}\n{json.dumps({'question': view}, ensure_ascii=False)}"


DENIED_NOTE = "Запрос отклонён, поручение не продолжится. Чтобы выполнить его снова, нужен новый вызов delegate."


def events_prompt(views: list[dict[str, Any]]) -> str:
    return f"{EVENT_PROMPT}\n{json.dumps({'events': views}, ensure_ascii=False)}"


def records(ctx: llm.ChatContext) -> list[Item]:
    items: list[Item] = []
    for item in ctx.items:
        if item.type == "message":
            items.append(
                Item(
                    item.id,
                    item.type,
                    item.role,
                    None,
                    approx_tokens(item.text_content or ""),
                    text=item.text_content or "",
                    summary=bool(item.extra.get(SUMMARY_KEY)),
                )
            )
        elif item.type == "function_call":
            items.append(
                Item(
                    item.id,
                    item.type,
                    None,
                    item.call_id,
                    approx_tokens(item.name + item.arguments),
                    text=f"{item.name}({item.arguments})",
                )
            )
        elif item.type == "function_call_output":
            items.append(
                Item(
                    item.id,
                    item.type,
                    None,
                    item.call_id,
                    approx_tokens(item.output),
                    text=item.output,
                )
            )
        else:
            items.append(Item(item.id, item.type, None, None, 0))
    return items


def entries(ctx: llm.ChatContext) -> list[Entry]:
    found: list[Entry] = []
    for item in ctx.items:
        if item.type == "message":
            found.append(
                Entry(
                    item.id,
                    item.type,
                    role=item.role,
                    text=item.text_content or "",
                    interrupted=item.interrupted,
                    started_at=item.metrics.get("started_speaking_at"),
                    stopped_at=item.metrics.get("stopped_speaking_at"),
                    created_at=item.created_at,
                )
            )
        elif item.type == "function_call":
            found.append(
                Entry(item.id, item.type, call_id=item.call_id, name=item.name)
            )
        elif item.type == "function_call_output":
            found.append(
                Entry(
                    item.id,
                    item.type,
                    call_id=item.call_id,
                    name=item.name,
                    output=item.output,
                )
            )
        else:
            found.append(Entry(item.id, item.type))
    return found


CODE_PREFIXES = (*FACT_PREFIXES, "route_", "answer_")


@dataclass(frozen=True)
class TurnState:
    calls: int


def turn_state(ctx: llm.ChatContext) -> TurnState:
    calls = 0
    for item in reversed(ctx.items):
        if item.type == "message" and item.role == "user":
            break
        if item.type == "function_call" and not item.call_id.startswith(CODE_PREFIXES):
            calls += 1
    return TurnState(calls)


def answered(item: llm.ChatChunk | str | FlushSentinel) -> bool:
    if isinstance(item, str):
        return bool(item.strip())
    if isinstance(item, llm.ChatChunk) and item.delta is not None:
        return bool(item.delta.tool_calls) or bool((item.delta.content or "").strip())
    return False


def talking(session: AgentSession[Any], voiced: SpeechHandle | None) -> bool:
    speech = session.current_speech
    return (
        speech is not None
        and speech is voiced
        and not speech.done()
        and not speech.interrupted
    )


async def _idle(session: AgentSession[Any]) -> bool:
    while True:
        try:
            await session.wait_for_idle()
        except ActivityClosedError:
            return False
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            continue
        return True


def last_message_at(ctx: llm.ChatContext) -> float | None:
    times = [
        item.created_at
        for item in ctx.items
        if item.type in ("function_call", "function_call_output")
        or (
            item.type == "message"
            and item.role in ("user", "assistant")
            and not item.extra.get(SUMMARY_KEY)
        )
    ]
    return max(times, default=None)


class VocaAgent(Agent):
    def __init__(
        self,
        *,
        loader: InstructionLoader,
        instructions: InstructionSet,
        log: JsonlLog,
        cards: CardState,
        ctx_high: int,
        ctx_low: int,
        chat_ctx: llm.ChatContext | None = None,
        limits: Limits | None = None,
        summarizer: Summarizer | None = None,
        clock: Callable[[], float] = time.time,
        compacted_at: float | None = None,
        delegation: DelegationService | None = None,
        sorter: Sorter | None = None,
        sorter_prompt: SorterPrompt | None = None,
        glue_window_s: float = 3.0,
        action_silence_s: float = 0.5,
        event_silence_s: float = EVENT_SILENCE_S,
        thresholds: Thresholds | None = None,
        approval_timeout_s: float = APPROVAL_TIMEOUT_S,
        approval_reminder_s: float = APPROVAL_REMINDER_S,
        memory_path: Path | None = None,
        models: Models | None = None,
        browser: Browser | None = None,
        load_words: frozenset[str] = frozenset(),
        wake_word: str = "загрузи",
        route_threshold: float | None = None,
        answer_threshold: float | None = None,
        answer_check_low: float | None = None,
        tools: list[llm.Tool] | None = None,
        complete: Complete | None = None,
        activation: bool = False,
        names: frozenset[str] = frozenset(),
        call_threshold: float = 1.0,
        stop_phrases: frozenset[tuple[str, ...]] = frozenset(),
        idle_s: float = 30.0,
        end_threshold: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        skills: SkillsTool | None = None,
        skill_model: Summarizer | None = None,
        skill_context_items: int = 20,
        agents: Sequence[tuple[str, str]] = (),
    ) -> None:
        assert sorter is None or sorter_prompt is not None
        memory = read_memory(memory_path) if memory_path is not None else None
        text = (
            instructions.text
            if memory is None
            else compose(instructions.text, memory.text)
        )
        super().__init__(instructions=text, chat_ctx=chat_ctx, tools=[*(tools or [])])
        self.agents = tuple(agents)
        if len(self.agents) > 1:
            agent_names = [name for name, _ in self.agents]

            async def delegate_many(
                context: RunContext[Any], task: str, agent: str = ""
            ) -> llm.ToolResult:
                if agent and agent not in agent_names:
                    raise ToolError(
                        f"Нет агента {agent}; есть: {', '.join(agent_names)}"
                    )
                return await self._delegate(context, task, agent or None)

            many = function_tool(
                delegate_many,
                name="delegate",
                description=(
                    "Поручить работу одному из агентов: код, репозитории, файлы, "
                    "серверы, логи, исследования, длинные тексты и всё, что требует "
                    "времени. task — полная формулировка поручения по-русски. "
                    f"agent — имя агента из списка, без него — {agent_names[0]}. Агенты: "
                    + "; ".join(
                        f"{name} — {description}" for name, description in self.agents
                    )
                ),
            )
            self._tools = [
                many if tool.id == "delegate" else tool for tool in self._tools
            ]
            self._chat_ctx = self._chat_ctx.copy(tools=self._tools)
        self.loader = loader
        self.current = instructions
        self.skipped = instructions.skipped
        self.log = log
        self.complete = complete
        self.memory_path = memory_path
        if memory is not None:
            self.log.write(
                "memory_loaded", chars=len(memory.text), sha256=memory.sha256
            )
        self.cards = cards
        self.ctx_high = ctx_high
        self.ctx_low = ctx_low
        self.limits = limits
        self.summarizer = summarizer
        self.pending: Pending | None = None
        self.on_compacted: OnCompacted | None = None
        self.clock = clock
        self.compacted_at = compacted_at if compacted_at is not None else self.clock()
        self.strikes = 0
        self.blocked_at: float | None = None
        self.delegation = delegation
        self.background: set[asyncio.Task[Any]] = set()
        self.deliverer: asyncio.Task[None] | None = None
        self.in_tool: set[str] = set()
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.queued: set[str] = set()
        self.retry: set[str] = set()
        self.present = asyncio.Event()
        self.playout: dict[str, bool] = {}
        self.stopped = False
        self.wake = asyncio.Event()
        self.speaker: AgentSession[Any] | None = None
        self.answered: dict[str, str] = {}
        self.waiting: dict[str, str] = {}
        self.notified: set[int] = set()
        self.replied_questions: set[str] = set()
        self.asked: dict[int, tuple[str, str]] = {}
        self.last_question: tuple[str, str] | None = None
        self.reminded: set[str] = set()
        self.reminding: set[str] = set()
        self.timers: set[int] = set()
        self.pressed: dict[str, str] = {}
        self.thresholds = thresholds or Thresholds()
        self.stream: Stream | None = None
        self.stream_said: SpeechHandle | None = None
        self.stream_read: SpeechHandle | None = None
        self.stream_closed = asyncio.Event()
        self.stream_closed.set()
        self.approval_timeout_s = approval_timeout_s
        self.approval_reminder_s = approval_reminder_s
        self.sorter = sorter
        self.sorter_prompt = sorter_prompt
        self.passed: list[tuple[str, Sorted | DecisionFailure, Ask]] = []
        self.voiced: SpeechHandle | None = None
        self.glue_window_s = glue_window_s
        self.action_silence_s = action_silence_s
        self.event_silence_s = event_silence_s
        self.user_speaking = False
        self.quiet_at = float("-inf")
        self.spoke_at = float("-inf")
        self.final_at = float("-inf")
        self.user_changed = asyncio.Event()
        self.activity = 0
        self.active_at = float("-inf")
        self.agent_state: str = "initializing"
        self.replied = False
        self.stalled: list[str] = []
        self.models = models
        self.browser = browser
        self.load_words = load_words
        self.waking = False
        self.wake_word = wake_word
        self.code_said: tuple[str, float] | None = None
        self.route_threshold = route_threshold
        self.answer_threshold = answer_threshold
        self.answer_check_low = answer_check_low
        self.on_archive: OnArchive | None = None
        self.route_said: str | None = None
        self.names = names
        self.call_threshold = call_threshold
        self.stop_phrases = stop_phrases
        self.idle_s = idle_s
        self.end_threshold = end_threshold
        self.sleep = sleep
        self.mode: Mode = "wait" if activation else "off"
        self.idle_task: asyncio.Task[None] | None = None
        self.waited: stt.SpeechEvent | None = None
        self.skills = skills
        self.skill_model = skill_model
        self.skill_context_items = skill_context_items
        self.skill_job: SkillJob | None = None
        self.skill_outcomes: dict[str, SkillOutcome] = {}

    def set_present(self, present: bool) -> None:
        if present:
            self.present.set()
        else:
            self.present.clear()

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        if self.stopped:
            coro.close()
            return
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self._finished)

    def _set_mode(self, to: Mode, by: str, **extra: object) -> None:
        if to == self.mode:
            return
        self.log.write("mode", **{"from": self.mode, "to": to, "by": by, **extra})
        self.mode = to
        self.cards.set_mode(to)
        if self.idle_task is not None and self.idle_task is not asyncio.current_task():
            self.idle_task.cancel()
        self.idle_task = None
        if to == "talk" and not self.stopped:
            self.idle_task = asyncio.create_task(self._idle_watch())
            self.background.add(self.idle_task)
            self.idle_task.add_done_callback(self._finished)

    async def _paused(self) -> bool:
        return (
            self.stream is not None
            or self.user_speaking
            or self.agent_state in BUSY
            or await self._answering()
            or bool(await self._requests())
        )

    async def _idle_watch(self) -> None:
        since = self.clock()
        while self.mode == "talk":
            left = max(since, self.active_at) + self.idle_s - self.clock()
            if left > 0:
                await self.sleep(left)
                continue
            if await self._paused():
                since = self.clock()
                continue
            if max(since, self.active_at) + self.idle_s - self.clock() > 0:
                continue
            self._set_mode("wait", "idle")
            return

    def _finished(self, task: asyncio.Task[Any]) -> None:
        self.background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logging.getLogger("voca.tasks").error(
                "delegation task failed", exc_info=task.exception()
            )

    def _put(self, key: str) -> bool:
        if key in self.queued or key in self.in_tool:
            return False
        if self.queue.empty():
            self.replied = self.agent_state in BUSY
        self.queued.add(key)
        self.queue.put_nowait(key)
        self.wake.set()
        return True

    def enqueue(self, task: Task) -> None:
        if task.is_open or task.delivered_at is not None:
            return
        self._put(task.tool_call_id)

    def _expiry(self, task: Task) -> None:
        key = task.tool_call_id
        previous, current = self.waiting.get(key), open_request(task)
        if previous is not None and previous != current:
            del self.waiting[key]
            if (
                self.answered.pop(key, None) != previous
                and task.status == TaskStatus.RUNNING
            ):
                self._spawn(
                    self._fact(
                        "list_tasks",
                        {},
                        {
                            "id": short_id(key),
                            "event": "approval_expired",
                            "by": "hermes",
                        },
                    )
                )
        if current is not None:
            self.waiting[key] = current

    def _task_row(self, task: Task, **extra: object) -> None:
        self.log.write(
            "task",
            tool_call_id=task.tool_call_id,
            status=task.status.value,
            run_id=task.run_id,
            error=task.error,
            delivered=task.delivered_at is not None,
            **extra,
        )

    def on_task_change(self, task: Task) -> None:
        key = task.tool_call_id
        self.cards.publish_task(task)
        extra = {"interrupted": self.playout.pop(key)} if key in self.playout else {}
        self._task_row(task, **extra)
        current = open_question(task)
        for event_id, (asked_key, request_id) in list(self.asked.items()):
            if asked_key == key and request_id != current:
                del self.asked[event_id]
        self.enqueue(task)
        self._expiry(task)
        if self.stream is not None:
            self._spawn(self._stream_prune())
        if task.status in (TaskStatus.WAITING_APPROVAL, TaskStatus.WAITING_ANSWER):
            self._spawn(self._track_requests())

    async def _track_requests(self) -> None:
        assert self.delegation is not None
        for event in await self.delegation.repo.list_events(open_only=True):
            if event.id is None:
                continue
            if event.kind == EventKind.QUESTION:
                if event.id not in self.asked:
                    self.asked[event.id] = (event.tool_call_id, event.request_id)
                    self._put(f"{QUESTION_KEY}{event.id}")
                continue
            if event.kind != EventKind.APPROVAL:
                continue
            if event.id not in self.notified:
                self.notified.add(event.id)
                self._put(f"{APPROVAL_KEY}{event.id}")
            if self.approval_reminder_s > 0 and event.id not in self.timers:
                self.timers.add(event.id)
                self._spawn(self._remind_at(event))

    async def _remind_at(self, event: Event) -> None:
        assert self.delegation is not None
        due = event.created_at + self.approval_timeout_s - self.approval_reminder_s
        await self.delegation.sleep(max(0.0, due - self.delegation.clock()))
        self._put(f"{REMIND_KEY}{event.id}")

    async def enqueue_undelivered(self) -> None:
        if self.delegation is None:
            return
        undelivered = await self.delegation.repo.list_undelivered()
        for task in await self.delegation.repo.list_open():
            current = open_request(task)
            if current is not None:
                self.waiting[task.tool_call_id] = current
        await self._track_requests()
        for task in undelivered:
            self.enqueue(task)

    def start_recover(self) -> None:
        if self.delegation is not None:
            self._spawn(self._recover())

    async def _recover(self) -> None:
        assert self.delegation is not None
        for task in await self.delegation.recover():
            self.enqueue(task)

    def start_delivery(
        self, session: AgentSession[Any], sent: Callable[[], Awaitable[None]]
    ) -> None:
        if self.delegation is not None and self.deliverer is None and not self.stopped:
            self.speaker = session
            self.deliverer = asyncio.create_task(self._deliver_loop(session, sent))
            self.deliverer.add_done_callback(self._delivery_done)

    def _delivery_done(self, task: asyncio.Task[None]) -> None:
        if self.stopped:
            return
        if task.cancelled():
            logging.getLogger("voca.tasks").error("delivery loop stopped: cancelled")
            return
        if task.exception() is not None:
            logging.getLogger("voca.tasks").error(
                "delivery loop stopped", exc_info=task.exception()
            )

    async def _ready(self, sent: Callable[[], Awaitable[None]]) -> None:
        while True:
            await self.present.wait()
            await sent()
            if self.present.is_set():
                return

    async def _deliver_loop(
        self, session: AgentSession[Any], sent: Callable[[], Awaitable[None]]
    ) -> None:
        while True:
            await self._ready(sent)
            if self.queue.empty():
                self.wake.clear()
                await self.wake.wait()
                continue
            key = self.queue.get_nowait()
            ok = True
            try:
                ok = await self._speak_events(session, key)
            except Exception:
                logging.getLogger("voca.tasks").exception("delivery failed: %s", key)
            if not ok:
                return

    async def _moment(self, session: AgentSession[Any]) -> bool:
        assert self.delegation is not None
        while True:
            if self.stream is not None:
                await self.stream_closed.wait()
                continue
            if not await _idle(session):
                return False
            if self.stream is not None:
                continue
            if self.replied:
                return True
            mark = self.activity
            await self.delegation.sleep(self.event_silence_s)
            if self.activity == mark and self.stream is None:
                return True

    async def _open_task(self, event: Event | None) -> Task | None:
        assert self.delegation is not None
        if event is None or event.kind != EventKind.APPROVAL:
            return None
        task = await self.delegation.repo.get(event.tool_call_id)
        if (
            task is None
            or open_request(task) != event.request_id
            or self.answered.get(task.tool_call_id) == event.request_id
        ):
            return None
        return task

    async def _asked_task(self, event: Event) -> Task | None:
        assert self.delegation is not None
        task = await self.delegation.repo.get(event.tool_call_id)
        if (
            task is None
            or open_question(task) != event.request_id
            or event.request_id in self.replied_questions
        ):
            return None
        return task

    async def _speak_events(self, session: AgentSession[Any], first: str) -> bool:
        assert self.delegation is not None
        taken = [first]
        try:
            if not await self._moment(session):
                return False
            while not self.queue.empty():
                taken.append(self.queue.get_nowait())
            tasks: list[Task] = []
            for key in taken:
                if key.startswith(
                    (APPROVAL_KEY, REMIND_KEY, BUTTON_KEY, QUESTION_KEY, SKILL_KEY)
                ):
                    continue
                task = await self.delegation.repo.get(key)
                if task is None or task.is_open or task.delivered_at is not None:
                    continue
                tasks.append(task)
            opened = await self.delegation.repo.list_events(open_only=True)
            requests = {
                str(event.id): event
                for event in opened
                if event.kind == EventKind.APPROVAL
            }
            questions = {
                str(event.id): event
                for event in opened
                if event.kind == EventKind.QUESTION
            }
            asked: list[tuple[str, Event, Task]] = []
            events = {
                event.tool_call_id: event
                for event in opened
                if event.kind in (EventKind.RESULT, EventKind.FAILURE)
            }
            now = self.delegation.clock()
            pressed: list[str] = []
            skilled: list[tuple[str, SkillOutcome]] = []
            notice: list[str] = []
            for key in taken:
                if key.startswith(SKILL_KEY):
                    written = self.skill_outcomes.get(key)
                    if written is not None:
                        skilled.append((key, written))
                    continue
                if key.startswith(QUESTION_KEY):
                    event = questions.get(key.removeprefix(QUESTION_KEY))
                    asked_task = (
                        None if event is None else await self._asked_task(event)
                    )
                    if event is not None and asked_task is not None:
                        asked.append((key, event, asked_task))
                    continue
                if key.startswith(BUTTON_KEY):
                    decided = self.pressed.pop(key, None)
                    if decided is not None:
                        pressed.append(
                            APPROVED_TEXT if decided == "approved" else DENIED_TEXT
                        )
                    continue
                if key.startswith(APPROVAL_KEY):
                    event = requests.get(key.removeprefix(APPROVAL_KEY))
                    if event is None:
                        continue
                elif key.startswith(REMIND_KEY):
                    event = requests.get(key.removeprefix(REMIND_KEY))
                    if (
                        event is None
                        or now >= event.created_at + self.approval_timeout_s
                    ):
                        continue
                else:
                    continue
                if await self._open_task(event) is None:
                    continue
                notice.append(key)
            asked.sort(key=lambda item: (item[1].created_at, item[1].id or 0))
            if not (tasks or notice or pressed or asked or skilled):
                return True
            if self.mode == "wait":
                self._set_mode("talk", "event")
            keys = [task.tool_call_id for task in tasks]
            if pressed:
                try:
                    answered = self._say_code(session, " ".join(pressed))
                except RuntimeError:
                    return False
                await answered.wait_for_playout()
            if skilled:
                for _, written in skilled:
                    if not written.noted:
                        await self._fact(
                            "skill_write",
                            {"op": written.op, "name": written.name},
                            written.output,
                            is_error=not written.ok,
                        )
                        written.noted = True
                try:
                    said = self._say_code(
                        session, " ".join(written.text for _, written in skilled)
                    )
                except RuntimeError:
                    return False
                await said.wait_for_playout()
                if said.interrupted:
                    if not await _idle(session):
                        return False
                    self.replied = False
                    self.retry.update(
                        [
                            *(key for key, _ in skilled),
                            *notice,
                            *keys,
                            *(key for key, _, _ in asked),
                        ]
                    )
                    return True
                for key, _ in skilled:
                    self.skill_outcomes.pop(key)
            if notice:
                try:
                    said = self._say_code(
                        session, notice_text(len(await self._requests()))
                    )
                except RuntimeError:
                    return False
                await said.wait_for_playout()
                if said.interrupted:
                    if not await _idle(session):
                        return False
                    self.replied = False
                    self.retry.update([*notice, *keys, *(key for key, _, _ in asked)])
                    return True
            if tasks:
                outcome = await self._speak_results(session, tasks, events, now)
                if outcome is not None:
                    if outcome:
                        self.retry.update(key for key, _, _ in asked)
                    return outcome
            for index, (key, event, task) in enumerate(asked):
                outcome = await self._speak_question(session, event, task, now)
                if outcome is not None:
                    if outcome:
                        self.retry.update(item[0] for item in asked[index:])
                    return outcome
            return True
        finally:
            self._settle(taken)

    async def _speak_results(
        self,
        session: AgentSession[Any],
        tasks: list[Task],
        events: dict[str, Event],
        now: float,
    ) -> bool | None:
        assert self.delegation is not None
        keys = [task.tool_call_id for task in tasks]
        spoken = list(keys)
        views = [
            notification_view(
                events[task.tool_call_id], task, now, result_limit=EVENT_RESULT_LIMIT
            )
            if task.tool_call_id in events
            else task_view(task, result_limit=EVENT_RESULT_LIMIT)
            for task in tasks
        ]
        for task in tasks:
            await self._remember(task, [])
        try:
            handle = session.generate_reply(
                instructions=events_prompt(views),
                tool_choice="none",
                allow_interruptions=True,
            )
        except RuntimeError:
            return False
        await handle.wait_for_playout()
        if handle.exception() is not None:
            logging.getLogger("voca.tasks").warning(
                "event reply failed: %s", spoken, exc_info=handle.exception()
            )
            for task in tasks:
                self._task_row(task, interrupted=handle.interrupted)
            self.stalled.extend(spoken)
            return True
        if heard(handle):
            for key in keys:
                self.playout[key] = False
                await self.delegation.mark_delivered(key)
            return None
        for task in tasks:
            self._task_row(task, interrupted=handle.interrupted)
        if not await _idle(session):
            return False
        if handle.interrupted:
            self.replied = False
        else:
            await self.delegation.sleep(UNHEARD_RETRY_S)
            self.replied = True
        self.retry.update(spoken)
        return True

    async def _speak_question(
        self, session: AgentSession[Any], event: Event, task: Task, now: float
    ) -> bool | None:
        assert self.delegation is not None
        try:
            handle = session.generate_reply(
                instructions=question_prompt(notification_view(event, task, now)),
                tool_choice="none",
                allow_interruptions=True,
            )
        except RuntimeError:
            return False
        await handle.wait_for_playout()
        if handle.exception() is None and heard(handle):
            self.last_question = (task.tool_call_id, event.request_id)
            await self._mark_question(handle, task.tool_call_id, event.request_id)
            return None
        if handle.exception() is not None:
            logging.getLogger("voca.tasks").warning(
                "question reply failed: %s",
                task.tool_call_id,
                exc_info=handle.exception(),
            )
        if not await _idle(session):
            return False
        if handle.interrupted:
            self.replied = False
        else:
            await self.delegation.sleep(UNHEARD_RETRY_S)
            self.replied = True
        return True

    async def _mark_question(
        self, handle: SpeechHandle, key: str, request_id: str
    ) -> None:
        spoken = {
            item.id
            for item in handle.chat_items
            if item.type == "message" and item.role == "assistant"
        }
        ctx = self.chat_ctx.copy()
        for item in ctx.items:
            if item.type == "message" and item.id in spoken:
                item.extra[QUESTION_MARK] = [key, request_id]
        await self.update_chat_ctx(ctx)

    def _say_code(
        self,
        session: AgentSession[Any],
        text: str,
        *,
        allow_interruptions: bool = True,
    ) -> SpeechHandle:
        handle = session.say(
            text, allow_interruptions=allow_interruptions, add_to_chat_ctx=False
        )
        self.code_said = (text, time.time())
        return handle

    def say_filler(self, session: AgentSession[Any], tool: str, text: str) -> None:
        try:
            self._say_code(session, text)
        except RuntimeError:
            logging.getLogger("voca.tools").warning("filler not spoken: %s", tool)
            return
        self.log.write("filler", tool=tool, text=text)

    def _settle(self, taken: list[str]) -> None:
        for key in taken:
            if key in self.retry:
                self.retry.discard(key)
                self.queue.put_nowait(key)
            elif key in self.stalled:
                continue
            else:
                self.queued.discard(key)

    async def _denied(self) -> set[str]:
        if self.delegation is None:
            return set()
        return {
            event.tool_call_id
            for event in await self.delegation.repo.list_events(open_only=False)
            if event.kind == EventKind.APPROVAL and event.closed_reason == DENIED
        }

    async def _remember(self, task: Task, spoken: list[llm.ChatItem]) -> None:
        call_id = f"delivery_{task.tool_call_id}"
        ctx = self.chat_ctx.copy()
        if ctx.get_by_id(call_id) is not None:
            return
        at = spoken[0].created_at if spoken else time.time()
        ctx.insert(
            [
                llm.FunctionCall(
                    id=call_id,
                    call_id=call_id,
                    name="delegate",
                    arguments=json.dumps({"task": task.text}, ensure_ascii=False),
                    created_at=at - 2e-6,
                ),
                llm.FunctionCallOutput(
                    id=f"{call_id}_output",
                    call_id=call_id,
                    name="delegate",
                    output=result_outcome(
                        task, task.tool_call_id in await self._denied()
                    ),
                    is_error=task.status != TaskStatus.SUCCEEDED,
                    created_at=at - 1e-6,
                ),
            ]
        )
        await self.update_chat_ctx(ctx)

    async def _fact(
        self,
        name: str,
        arguments: dict[str, Any],
        output: dict[str, Any],
        *,
        is_error: bool = False,
    ) -> None:
        call_id = f"voca_{uuid.uuid4().hex[:16]}"
        at = time.time()
        ctx = self.chat_ctx.copy()
        ctx.insert(
            [
                llm.FunctionCall(
                    id=call_id,
                    call_id=call_id,
                    name=name,
                    arguments=json.dumps(arguments, ensure_ascii=False),
                    created_at=at - 2e-6,
                ),
                llm.FunctionCallOutput(
                    id=f"{call_id}_output",
                    call_id=call_id,
                    name=name,
                    output=json.dumps(output, ensure_ascii=False),
                    is_error=is_error,
                    created_at=at - 1e-6,
                ),
            ]
        )
        await self.update_chat_ctx(ctx)

    async def approve_from_page(
        self, key: str, request_id: str, choice: Choice
    ) -> dict[str, Any]:
        if self.delegation is None:
            return {"ok": False, "error": DELEGATE_UNAVAILABLE}
        task = await self.delegation.repo.get(key)
        if (
            task is None
            or task.status != TaskStatus.WAITING_APPROVAL
            or task.approval is None
            or task.approval.get("request_id") != request_id
        ):
            return {"ok": False, "error": APPROVAL_GONE}
        try:
            await self.delegation.approve(key, choice, expected=task.approval)
        except (ApprovalNotActive, TaskNotFound):
            return {"ok": False, "error": APPROVAL_GONE}
        except DelegationError:
            return {"ok": False, "error": APPROVAL_FAILED}
        self.answered[key] = request_id
        event = "approved" if choice == "once" else "denied"
        output: dict[str, Any] = {"id": short_id(key), "event": event, "by": "button"}
        if choice == "deny":
            output["note"] = DENIED_NOTE
        await self._fact("list_tasks", {}, output)
        self._task_row(task, approval=choice, by="button")
        self.pressed[f"{BUTTON_KEY}{key}"] = event
        await self._stream_prune()
        self._put(f"{BUTTON_KEY}{key}")
        return {"ok": True}

    async def cancel_from_page(self, key: str) -> dict[str, Any]:
        if self.delegation is None:
            return {"ok": False, "error": DELEGATE_UNAVAILABLE}
        task = await self.delegation.repo.get(key)
        if task is None:
            return {"ok": False, "error": TASK_UNKNOWN}
        if not task.is_open:
            return {"ok": False, "error": TASK_CLOSED}
        self.in_tool.add(key)
        self._spawn(self._cancel_by_button(key))
        return {"ok": True}

    async def activation_from_page(
        self, mode: Literal["off", "wait"]
    ) -> dict[str, Any]:
        self._set_mode(mode, "button")
        return {"ok": True}

    async def _cancel_by_button(self, key: str) -> None:
        assert self.delegation is not None
        try:
            final = await self.delegation.cancel(key)
        except DelegationError as error:
            logging.getLogger("voca.tasks").warning("cancel failed: %s: %r", key, error)
            return
        finally:
            self.in_tool.discard(key)
        view = task_view(final)
        output = {"id": view["id"], "event": "cancelled", "by": "button"}
        output.update(
            {
                field: view[field]
                for field in ("status", "error", "result")
                if field in view
            }
        )
        await self._fact("list_tasks", {}, output)

    async def _pick_task(
        self,
        id: str | None,
        allowed: Callable[[Task], bool],
        unfit: str = TASK_UNKNOWN,
    ) -> Task:
        assert self.delegation is not None
        found = await self.delegation.repo.list_open()
        candidates = [task for task in found if allowed(task)]
        if (
            id
            and not any(task.tool_call_id.startswith(id) for task in candidates)
            and any(task.tool_call_id.startswith(id) for task in found)
        ):
            raise ToolError(unfit)
        if id:
            exact = [task for task in candidates if task.tool_call_id == id]
            if exact:
                return exact[0]
            candidates = [
                task for task in candidates if task.tool_call_id.startswith(id)
            ]
            if not candidates:
                closed = await self.delegation.repo.get(id)
                if closed is not None and not closed.is_open:
                    raise ToolError(TASK_CLOSED)
        if not candidates:
            raise ToolError(TASK_UNKNOWN)
        if len(candidates) > 1:
            raise ToolError(TASK_AMBIGUOUS)
        return candidates[0]

    async def stop_delegation(self) -> None:
        self.stopped = True
        tasks = [*self.background]
        if self.deliverer is not None:
            tasks.append(self.deliverer)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def maybe_compact(self) -> None:
        if (
            self.limits is None
            or self.summarizer is None
            or self.limits.threshold == 0
            or self.pending is not None
        ):
            return
        items = records(self.chat_ctx.copy())
        total = estimate(items)
        if total < self.limits.threshold:
            return
        if self.strikes >= BLOCK_STRIKES:
            now = self.clock()
            if self.blocked_at is None:
                self.blocked_at = now
                self.log.write(
                    "compaction_blocked",
                    strikes=self.strikes,
                    estimate=total,
                    threshold=self.limits.threshold,
                    retry_in_s=BLOCK_RETRY_S,
                )
                return
            if now - self.blocked_at < BLOCK_RETRY_S:
                return
            self.strikes = 1
            self.blocked_at = None
        self.start_compaction("threshold", items)

    def start_compaction(self, trigger: str, items: list[Item]) -> bool:
        assert self.limits is not None and self.summarizer is not None
        found = plan(items, self.limits)
        if found is None:
            return False
        if not self.summarizer.ready:
            self.log.write(
                "compaction_failed",
                trigger=trigger,
                reason="no_key",
                estimate_before=found.estimate_before,
                ms=0,
            )
            return False
        prompt = build_prompt(
            found.middle,
            found.previous_body,
            today=date.today(),
            budget=summary_budget(found.folded_tokens),
        )
        self.pending = Pending(
            found, asyncio.create_task(self.summarizer.summarize(prompt)), trigger
        )
        return True

    def check_due(self) -> Trigger | None:
        if self.limits is None or self.summarizer is None or self.pending is not None:
            return None
        ctx = self.chat_ctx.copy()
        items = records(ctx)
        last = last_message_at(ctx)
        trigger = due(
            datetime.fromtimestamp(self.clock()),
            None if last is None else datetime.fromtimestamp(last),
            datetime.fromtimestamp(self.compacted_at),
            self.limits.idle_hours,
            self.limits.daily_at,
            estimate(items),
            self.limits.tail_budget,
        )
        if trigger is not None and self.start_compaction(trigger, items):
            return trigger
        return None

    async def accept_compaction(self) -> bool:
        pending = self.pending
        if pending is None or not pending.task.done():
            return False
        self.pending = None
        error = pending.task.exception()
        result = pending.task.result() if error is None else Failure("error", 0)
        if isinstance(result, Failure):
            named = {} if error is None else {"error": type(error).__name__}
            self.log.write(
                "compaction_failed",
                trigger=pending.trigger,
                reason=result.reason,
                estimate_before=pending.plan.estimate_before,
                ms=result.ms,
                **named,
            )
            return False
        ctx = self.chat_ctx.copy()
        ctx.items = [
            item
            for item in ctx.items
            if item.id not in pending.plan.folded
            and item.id != pending.plan.previous_id
        ]
        anchor = split_turns(records(ctx))[0][0]
        index = ctx.index_by_id(anchor.id)
        assert index is not None
        at = ctx.items[index].created_at - 1e-6
        message = llm.ChatMessage(
            role="assistant",
            content=[wrap(result.body)],
            extra={SUMMARY_KEY: True},
            created_at=at,
        )
        ctx.items.insert(index, message)
        await self.update_chat_ctx(ctx)
        after = estimate(records(self.chat_ctx.copy()))
        if pending.trigger == "threshold":
            if self.limits is not None and after >= self.limits.threshold:
                self.strikes += 1
            else:
                self.strikes = 0
        data: dict[str, object] = {
            "trigger": pending.trigger,
            "estimate_before": pending.plan.estimate_before,
            "after": after,
            "folded_turns": pending.plan.folded_turns,
        }
        self.log.write("compaction", **data, ms=result.ms, summary_tokens=result.tokens)
        self.compacted_at = self.clock()
        if self.on_compacted is not None:
            self.on_compacted(message.id, at, result.body, data)
        return True

    async def refresh_instructions(self) -> bool:
        text = self.current.text
        if self.memory_path is not None:
            memory = read_memory(self.memory_path)
            self.log.write(
                "memory_loaded", chars=len(memory.text), sha256=memory.sha256
            )
            text = compose(text, memory.text)
        if text == self.instructions:
            return False
        await self.update_instructions(text)
        return True

    def cancel_compaction(self) -> None:
        if self.pending is not None:
            self.pending.task.cancel()
        self.pending = None

    def on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        self.activity += 1
        self.active_at = self.clock()
        self.agent_state = ev.new_state
        if ev.new_state in BUSY:
            self.replied = True
        if ev.new_state == "thinking":
            self._unstall()
        if ev.new_state == "speaking":
            self.voiced = self.session.current_speech

    def on_user_state(self, ev: UserStateChangedEvent) -> None:
        self.activity += 1
        self.active_at = self.clock()
        if ev.new_state == "speaking":
            self.user_speaking = True
            self.spoke_at = ev.created_at
            self._unstall()
        elif ev.old_state == "speaking":
            self.user_speaking = False
            self.quiet_at = ev.created_at
        self.user_changed.set()
        self.user_changed = asyncio.Event()

    def on_user_transcribed(self, ev: UserInputTranscribedEvent) -> None:
        if not ev.is_final:
            return
        self.activity += 1
        self.final_at = ev.created_at
        self.active_at = self.clock()
        self.user_changed.set()
        self.user_changed = asyncio.Event()

    def _unstall(self) -> None:
        for key in self.stalled:
            self.queue.put_nowait(key)
        self.stalled.clear()
        self.wake.set()

    async def _hold(self, handle: SpeechHandle) -> bool:
        while not handle.interrupted:
            now = self.clock()
            timeout: float | None = None
            if self.user_speaking:
                pass
            elif self.final_at < self.spoke_at and now < self.quiet_at + FINAL_WAIT_S:
                timeout = self.quiet_at + FINAL_WAIT_S - now
            else:
                since = max(self.quiet_at, self.final_at)
                timeout = self.action_silence_s - (now - since)
                if timeout <= 0:
                    return True
            fut = asyncio.ensure_future(
                asyncio.wait_for(self.user_changed.wait(), timeout=timeout)
            )
            try:
                await handle.wait_if_not_interrupted([fut])
            except TimeoutError:
                pass
            finally:
                if not fut.done():
                    fut.cancel()
        return False

    async def _sort(
        self,
        text: str,
        branch: str,
        *,
        speaking: bool,
        ask: Ask,
        agent_last: str,
        call: bool = False,
    ) -> tuple[bool, Sorted | DecisionFailure]:
        assert self.sorter is not None and self.sorter_prompt is not None
        result = await self.sorter.sort(
            sorter_state(agent_last, text, sorted(self.names) if call else ()),
            ask=ask,
            call=call,
        )
        dropped = drop(text, result, self.sorter_prompt, speaking=speaking)
        if isinstance(result, Sorted):
            answers: dict[str, object] = {}
            if result.read is not None:
                answers["read"] = result.read
                answers["read_confidence"] = result.read_confidence
            if result.move is not None:
                answers["move"] = result.move
                answers["move_confidence"] = result.move_confidence
            if result.route is not None:
                answers["route"] = result.route
                answers["route_confidence"] = result.route_confidence
            if result.answer is not None:
                answers["answer"] = result.answer
                answers["answer_confidence"] = result.answer_confidence
            if result.call is not None:
                answers["call"] = result.call
                answers["call_confidence"] = result.call_confidence
            self.log.write(
                "sorter",
                branch=branch,
                **({} if branch == "wait" else {"text": text}),
                speaking=speaking,
                dropped=dropped,
                ms=result.ms,
                ask=ask,
                choice=result.kind,
                confidence=result.confidence,
                **answers,
            )
        else:
            self.log.write(
                "sorter",
                branch=branch,
                **({} if branch == "wait" else {"text": text}),
                speaking=speaking,
                dropped=dropped,
                ms=result.ms,
                ask=ask,
                fallback=result.reason,
            )
        return dropped, result

    def _agent_last(self) -> str:
        for item in reversed(self.chat_ctx.items):
            if item.type == "message" and item.role == "assistant":
                if self.code_said is not None and self.code_said[1] > item.created_at:
                    return self.code_said[0]
                return item.text_content or ""
        return "" if self.code_said is None else self.code_said[0]

    async def _screen(
        self,
        events: AsyncIterable[stt.SpeechEvent | str],
        speaking: Callable[[], bool],
    ) -> AsyncGenerator[stt.SpeechEvent | str]:
        async for event in events:
            if (
                self.sorter is None
                or not isinstance(event, stt.SpeechEvent)
                or event.type != stt.SpeechEventType.FINAL_TRANSCRIPT
                or not event.alternatives
            ):
                yield event
                continue
            text = event.alternatives[0].text.strip()
            if event is self.waited:
                self.waited = None
                yield event
                continue
            if not text or not speaking() or self.stream is not None:
                yield event
                continue
            ask: Ask = "read" if await self._requests() else "plain"
            dropped, result = await self._sort(
                text, "stt", speaking=True, ask=ask, agent_last=self._agent_last()
            )
            if (
                dropped
                and self._ending(text, result) is None
                and not self._leaving(text)
                and not await self._answering()
            ):
                self._drop_final()
                continue
            self.passed.append((text, result, ask))
            yield event

    def _drop_final(self) -> None:
        self.final_at = self.clock()
        self.user_changed.set()
        self.user_changed = asyncio.Event()

    async def _wait_step(
        self, events: AsyncIterable[stt.SpeechEvent | str]
    ) -> AsyncGenerator[stt.SpeechEvent | str]:
        async for event in events:
            if (
                not isinstance(event, stt.SpeechEvent)
                or event.type != stt.SpeechEventType.FINAL_TRANSCRIPT
                or not event.alternatives
            ):
                yield event
                continue
            text = event.alternatives[0].text.strip()
            if not text or self.mode == "off":
                yield event
                continue
            found = words(text)
            if self.mode == "talk":
                yield event
                continue
            if not any(named(word, self.names) for word in found):
                self.log.write("wait_drop", stage="name")
                self._drop_final()
                continue
            if self.sorter is None:
                self._set_mode("talk", "call", fallback="disabled")
                passed = None
            else:
                ask: Ask = "read" if await self._requests() else "plain"
                _, result = await self._sort(
                    text,
                    "wait",
                    speaking=False,
                    ask=ask,
                    agent_last=self._agent_last(),
                    call=True,
                )
                if isinstance(result, DecisionFailure):
                    self._set_mode("talk", "call", fallback=result.reason)
                elif (
                    result.call == "call"
                    and result.call_confidence >= self.call_threshold
                ):
                    self._set_mode("talk", "call", confidence=result.call_confidence)
                else:
                    self.log.write("wait_drop", stage="model", ms=result.ms)
                    self._drop_final()
                    continue
                passed = (text, result, ask)
            if all(named(word, self.names) for word in found):
                self._drop_final()
                continue
            if passed is not None:
                self.passed.append(passed)
                self.waited = event
            yield event

    def _ending(
        self, text: str, result: Sorted | DecisionFailure | None
    ) -> tuple[str, dict[str, object]] | None:
        if self.mode != "talk" or self.stream is not None or self._leaving(text):
            return None
        if self._stop_phrase(text):
            return "phrase", {}
        if (
            isinstance(result, Sorted)
            and result.route == "end"
            and result.route_confidence >= self.end_threshold
        ):
            return "end", {"confidence": result.route_confidence}
        return None

    def _stop_phrase(self, text: str) -> bool:
        if self._unnamed(text) in self.stop_phrases:
            return True
        clauses = [
            clause
            for clause in (self._unnamed(part) for part in CLAUSE_BREAK.split(text))
            if clause
        ]
        return bool(clauses) and all(clause in self.stop_phrases for clause in clauses)

    def _unnamed(self, text: str) -> tuple[str, ...]:
        return tuple(word for word in words(text) if not named(word, self.names))

    def _leaving(self, text: str) -> bool:
        return (
            self.mode == "talk"
            and self.stream is None
            and any(word.startswith(LEAVE_STEM) for word in words(text))
        )

    def _end_turn(self, text: str, result: Sorted | DecisionFailure | None) -> None:
        ending = self._ending(text, result)
        if ending is None:
            return
        try:
            self._say_code(self.session, WAIT_TEXT)
        except RuntimeError:
            pass
        self._set_mode("wait", ending[0], **ending[1])
        raise StopResponse()

    async def stt_node(
        self, audio: AsyncIterable[rtc.AudioFrame], model_settings: ModelSettings
    ) -> AsyncGenerator[stt.SpeechEvent | str]:
        async for event in self._screen(
            self._wait_step(Agent.default.stt_node(self, audio, model_settings)),
            lambda: talking(self.session, self.voiced),
        ):
            yield event

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if self.models is not None and not self.models.running("llm"):
            await self._asleep_turn(new_message.text_content or "")
        streamed = False
        stream = self.stream
        if stream is not None:
            stream.busy = True
            try:
                streamed = await self._stream_turn(new_message)
            finally:
                stream.busy = False
                await self._stream_prune()
        started_at = new_message.metrics.get("started_speaking_at")
        if started_at is None:
            started_at = new_message.created_at
        glued = glue(
            entries(self.chat_ctx),
            started_at=started_at,
            window_s=self.glue_window_s,
        )
        pairs = await self._requests()
        cached: tuple[str, Sorted | DecisionFailure, Ask] | None = None
        noise = False
        if self.sorter is not None and not streamed:
            text = new_message.text_content or ""
            ask: Ask = "read" if pairs else "plain"
            passed, self.passed = self.passed, []
            cached = next((p for p in passed if p[0] == text and p[2] == ask), None)
            if glued is None and cached is not None and self.sorter_prompt is not None:
                noise = drop(text, cached[1], self.sorter_prompt, speaking=True)
            dropped = False
            if (
                glued is None
                and cached is None
                and text != " ".join(p[0] for p in passed)
            ):
                dropped, result = await self._sort(
                    text,
                    "hook",
                    speaking=False,
                    ask=ask,
                    agent_last=self._agent_last(),
                )
                cached = (text, result, ask)
            self._end_turn(text, cached[1] if cached is not None else None)
            if dropped and not await self._answering():
                raise StopResponse()
            noise = noise or dropped
            if (
                cached is not None
                and isinstance(cached[1], Sorted)
                and cached[1].read == "read"
                and not (
                    cached[1].route == "work"
                    and self.route_threshold is not None
                    and cached[1].route_confidence >= self.route_threshold
                )
            ):
                await self._open_stream(pairs)
                raise StopResponse()
        elif not streamed:
            self._end_turn(new_message.text_content or "", None)
        changed = False
        if glued is not None:
            ctx = self.chat_ctx.copy()
            ctx.items = [item for item in ctx.items if item.id not in glued.drop]
            await self.update_chat_ctx(ctx)
            new_message.content = [
                f"{glued.fragment} {new_message.text_content or ''}".strip()
            ]
            self.log.write(
                "glue",
                removed=len(glued.drop),
                fragment=glued.fragment,
                gap_s=round(glued.gap_s, 3),
            )
            changed = True
        if not streamed and self.delegation is not None:
            await self._waiting_turn(new_message, noise)
        if (
            self.sorter is not None
            and not streamed
            and self.delegation is not None
            and self.route_threshold is not None
        ):
            text = new_message.text_content or ""
            if glued is None and cached is not None:
                result = cached[1]
            else:
                _, result = await self._sort(
                    text,
                    "hook",
                    speaking=False,
                    ask="route",
                    agent_last=self._agent_last(),
                )
            decision = decide(
                result,
                self.route_threshold,
                answering=await self._answering(),
            )
            if decision == "steer":
                assert isinstance(result, Sorted)
                self.log.write(
                    "routed",
                    action="steer",
                    id=None,
                    text=text,
                    route_confidence=result.route_confidence,
                )
            elif decision == "work":
                assert isinstance(result, Sorted)
                await self._route_turn(new_message, result.route_confidence)
        reload = False
        loaded = self.loader.load()
        if (loaded.sha256, loaded.source, loaded.error) != (
            self.current.sha256,
            self.current.source,
            self.current.error,
        ):
            if loaded.sha256 != self.current.sha256:
                reload = True
            self.current = loaded
            self.log.write(
                "instructions",
                sha256=loaded.sha256,
                source=loaded.source,
                error=loaded.error,
            )
            self.cards.set_instructions(loaded)
        if loaded.skipped != self.skipped:
            self.skipped = loaded.skipped
            self.log.write("skill_skipped", skipped=skipped_rows(loaded.skipped))
        if await self.accept_compaction():
            changed = True
            reload = True
        if reload and await self.refresh_instructions():
            changed = True
        ctx = self.chat_ctx.copy()
        trim = trim_chat_ctx(records(ctx), high=self.ctx_high, low=self.ctx_low)
        if trim is not None:
            ctx.items = [item for item in ctx.items if item.id not in trim.drop]
            await self.update_chat_ctx(ctx)
            self.log.write(
                "context_trimmed",
                removed=len(trim.drop),
                estimate_before=trim.estimate_before,
                after=trim.estimate_after,
            )
            changed = True
        self.check_due()
        if changed:
            turn_ctx.items = self.chat_ctx.copy().items

    def _dialogue(self) -> list[tuple[str, str]]:
        return [
            (item.role, item.text_content)
            for item in self.chat_ctx.items
            if item.type == "message"
            and item.role in ("user", "assistant")
            and item.text_content
            and not item.extra.get(SUMMARY_KEY)
        ]

    async def _asked_task_of(self, asked: tuple[str, str] | None) -> Task | None:
        assert self.delegation is not None
        if asked is None:
            return None
        key, request_id = asked
        task = await self.delegation.repo.get(key)
        if (
            task is None
            or open_question(task) != request_id
            or request_id in self.replied_questions
        ):
            return None
        return task

    def _live_question(self) -> tuple[str, str] | None:
        for item in reversed(self.chat_ctx.items):
            if item.type in ("function_call", "function_call_output"):
                return None
            if item.type != "message" or item.role != "assistant":
                continue
            if self.code_said is not None and self.code_said[1] > item.created_at:
                return None
            mark = item.extra.get(QUESTION_MARK)
            if isinstance(mark, list) and len(mark) == 2:
                return (str(mark[0]), str(mark[1]))
            return None
        return None

    async def _waiting_turn(self, new_message: llm.ChatMessage, noise: bool) -> None:
        live = self._live_question()
        task = await self._asked_task_of(live or self.last_question)
        choice = None
        if (
            live is not None
            and task is not None
            and task.question is not None
            and self.sorter is not None
            and self.answer_threshold is not None
        ):
            question = str(task.question.get("question") or "")
            choices = [str(choice) for choice in task.question.get("choices") or []]
            _, result = await self._sort(
                new_message.text_content or "",
                "hook",
                speaking=False,
                ask="answer",
                agent_last=answer_last(question, choices),
            )
            if (
                isinstance(result, Sorted)
                and result.answer in ("answer", "ask")
                and result.answer_confidence >= self.answer_threshold
            ):
                choice = result.answer
            elif (
                isinstance(result, Sorted)
                and result.answer == "answer"
                and self.answer_check_low is not None
                and result.answer_confidence >= self.answer_check_low
            ):
                verdict = await self._check_answer(
                    question,
                    choices,
                    new_message.text_content or "",
                    result.answer_confidence,
                )
                if (
                    verdict in ("answer", "ask")
                    and self._live_question() == live
                    and await self._asked_task_of(live) is not None
                ):
                    choice = verdict
            if choice == "answer":
                await self._answer_hermes(task, new_message)
            elif choice == "ask":
                await self._explain_turn(task, new_message, question, choices)
        if noise and choice is None:
            raise StopResponse()
        if task is not None:
            self._remind_question(task)

    def _remind_question(self, task: Task) -> None:
        request_id = open_question(task)
        if (
            request_id is None
            or request_id in self.reminded
            or request_id in self.reminding
            or self.speaker is None
        ):
            return
        self.reminded.add(request_id)
        self.reminding.add(request_id)
        self._spawn(self._remind_later(self.speaker, task.tool_call_id, request_id))

    def _heard(self, key: str, request_id: str) -> bool:
        return (key, request_id) == self.last_question or any(
            item.type == "message"
            and item.extra.get(QUESTION_MARK) == [key, request_id]
            for item in self.chat_ctx.items
        )

    def _refuse_answer(self, tasks: list[Task]) -> NoReturn:
        for task in tasks:
            request_id = open_question(task)
            if request_id is not None and self._heard(task.tool_call_id, request_id):
                self.reminded.discard(request_id)
                self._remind_question(task)
        raise ToolError(NOT_ANSWERABLE)

    async def _remind_later(
        self, session: AgentSession[Any], key: str, request_id: str
    ) -> None:
        assert self.delegation is not None
        try:
            while True:
                if not await _idle(session):
                    return
                mark = self.activity
                await self.delegation.sleep(self.event_silence_s)
                if self.activity == mark and self.stream is None:
                    break
            task = await self._asked_task_of((key, request_id))
            if task is None or task.question is None:
                return
            question = str(task.question.get("question") or "")
            choices = [str(choice) for choice in task.question.get("choices") or []]
            spoken = question_again(question, choices)
            try:
                handle = self._say_code(session, spoken)
            except RuntimeError:
                return
            own = self.code_said
            await handle.wait_for_playout()
            if handle.interrupted or own is None or self.code_said != own:
                return
            said = llm.ChatMessage(
                role="assistant",
                content=[spoken],
                extra={QUESTION_MARK: [key, request_id]},
                created_at=own[1],
            )
            ctx = self.chat_ctx.copy()
            ctx.insert(said)
            await self.update_chat_ctx(ctx)
            if self.on_archive is not None:
                self.on_archive([said])
            self.last_question = (key, request_id)
            self.log.write("question_reminded", id=short_id(key), request_id=request_id)
        finally:
            self.reminding.discard(request_id)

    async def _answer_hermes(self, task: Task, new_message: llm.ChatMessage) -> None:
        assert self.delegation is not None
        text = new_message.text_content or ""
        key = short_id(task.tool_call_id)
        try:
            answered = await self.delegation.steer(
                task.tool_call_id, text, open_question(task)
            )
        except DelegationError:
            logging.getLogger("voca.tasks").warning("answer not sent: %s", key)
            return
        if answered is not None:
            self.replied_questions.add(str(answered.get("request_id")))
        output = json.dumps(
            {
                "id": key,
                "event": "answered" if answered is not None else "steered",
                "accepted": True,
            },
            ensure_ascii=False,
        )
        try:
            self._say_code(self.session, ANSWER_PHRASE)
        except RuntimeError:
            logging.getLogger("voca.tasks").warning("answer not spoken: %s", key)
        call_id = f"answer_{uuid.uuid4().hex}"
        at = time.time()
        items: list[llm.ChatItem] = [
            new_message,
            llm.FunctionCall(
                id=call_id,
                call_id=call_id,
                name="steer_task",
                arguments=json.dumps({"text": text, "id": key}, ensure_ascii=False),
                created_at=at - 2e-6,
            ),
            llm.FunctionCallOutput(
                id=f"{call_id}_output",
                call_id=call_id,
                name="steer_task",
                output=output,
                is_error=False,
                created_at=at - 1e-6,
            ),
        ]
        ctx = self.chat_ctx.copy()
        ctx.insert(items)
        await self.update_chat_ctx(ctx)
        if self.on_archive is not None:
            self.on_archive(items)
        self.log.write(
            "routed", action="answered", id=key, text=text, route_confidence=None
        )
        raise StopResponse()

    async def _check_answer(
        self, question: str, choices: list[str], text: str, confidence: float
    ) -> Answer:
        started = time.monotonic()
        verdict: Answer = "other"
        reason: str | None = "error"
        model = self.session.llm
        if isinstance(model, llm.LLM):
            ctx = llm.ChatContext.empty()
            ctx.add_message(
                role="system", content=answer_check_prompt(question, choices)
            )
            ctx.add_message(role="user", content=text)
            parts: list[str] = []
            try:
                async with asyncio.timeout(CHECK_TIMEOUT_S):
                    async with model.chat(
                        chat_ctx=ctx, extra_kwargs={"temperature": 0}
                    ) as stream:
                        async for chunk in stream:
                            if chunk.delta is not None and chunk.delta.content:
                                parts.append(chunk.delta.content)
                found, rest, inside = scan("".join(parts), False)
                read = read_check(found if inside else found + rest)
                verdict = read or "other"
                reason = None if read is not None else "unparsed"
            except TimeoutError:
                logging.getLogger("voca.tasks").warning("answer check timed out")
                reason = "timeout"
            except Exception:
                logging.getLogger("voca.tasks").warning(
                    "answer check failed", exc_info=True
                )
        self.log.write(
            "answer_check",
            gate_confidence=confidence,
            verdict=verdict,
            reason=reason,
            ms=round((time.monotonic() - started) * 1000),
        )
        return verdict

    async def _explain_question(
        self, task: Task, question: str, choices: list[str], text: str
    ) -> str:
        model = self.session.llm
        if not isinstance(model, llm.LLM):
            return QUESTION_UNKNOWN
        ctx = llm.ChatContext.empty()
        ctx.add_message(
            role="system",
            content=question_ask_prompt(
                clip(task.text, APPROVAL_LIMIT), question, choices
            ),
        )
        ctx.add_message(role="user", content=text)
        parts: list[str] = []
        try:
            async with asyncio.timeout(ASK_TIMEOUT_S):
                async with model.chat(chat_ctx=ctx) as stream:
                    async for chunk in stream:
                        if chunk.delta is not None and chunk.delta.content:
                            parts.append(chunk.delta.content)
        except Exception:
            logging.getLogger("voca.tasks").warning(
                "question ask failed", exc_info=True
            )
            return QUESTION_UNKNOWN
        found, rest, inside = scan("".join(parts), False)
        return clip(found if inside else found + rest) or QUESTION_UNKNOWN

    async def _explain_turn(
        self,
        task: Task,
        new_message: llm.ChatMessage,
        question: str,
        choices: list[str],
    ) -> NoReturn:
        started = time.monotonic()
        text = new_message.text_content or ""
        explanation = await self._explain_question(task, question, choices, text)
        spoken = f"{explanation} {question_again(question, choices)}"
        key = short_id(task.tool_call_id)
        try:
            self._say_code(self.session, spoken)
        except RuntimeError:
            logging.getLogger("voca.tasks").warning("explanation not spoken: %s", key)
        said = llm.ChatMessage(
            role="assistant",
            content=[spoken],
            extra={QUESTION_MARK: [task.tool_call_id, open_question(task)]},
        )
        items: list[llm.ChatItem] = [new_message, said]
        ctx = self.chat_ctx.copy()
        ctx.insert(items)
        await self.update_chat_ctx(ctx)
        if self.on_archive is not None:
            self.on_archive(items)
        self.log.write(
            "routed",
            action="explained",
            id=key,
            text=text,
            route_confidence=None,
            ms=round((time.monotonic() - started) * 1000),
        )
        raise StopResponse()

    async def _route_turn(
        self, new_message: llm.ChatMessage, confidence: float
    ) -> NoReturn:
        assert self.delegation is not None
        text = new_message.text_content or ""
        if not await self._quiet():
            ctx = self.chat_ctx.copy()
            ctx.insert(new_message)
            await self.update_chat_ctx(ctx)
            self.log.write(
                "routed",
                action="deferred",
                id=None,
                text=text,
                route_confidence=confidence,
            )
            raise StopResponse()
        open_tasks = [
            (short_id(task.tool_call_id), task.text, task.status.value)
            for task in await self.delegation.repo.list_open()
        ]
        key = f"route_{uuid.uuid4().hex}"
        input = task_input(text, self._dialogue(), open_tasks)
        failed = False
        try:
            await self._send(key, text, input)
        except Unavailable:
            failed = True
        if failed:
            phrase = FAILED_PHRASE
        else:
            phrase = pick(PHRASES, self.route_said)
            self.route_said = phrase
        try:
            self._say_code(self.session, phrase)
        except RuntimeError:
            logging.getLogger("voca.tasks").warning(
                "delegation acknowledgement not spoken: %s", key
            )
        output: dict[str, Any] = (
            {"id": short_id(key), "error": DELEGATE_UNAVAILABLE}
            if failed
            else {"id": short_id(key), "event": "submitted"}
        )
        at = time.time()
        items: list[llm.ChatItem] = [
            new_message,
            llm.FunctionCall(
                id=key,
                call_id=key,
                name="delegate",
                arguments=json.dumps({"task": text}, ensure_ascii=False),
                created_at=at - 2e-6,
            ),
            llm.FunctionCallOutput(
                id=f"{key}_output",
                call_id=key,
                name="delegate",
                output=json.dumps(output, ensure_ascii=False),
                is_error=failed,
                created_at=at - 1e-6,
            ),
        ]
        ctx = self.chat_ctx.copy()
        ctx.insert(items)
        await self.update_chat_ctx(ctx)
        if self.on_archive is not None:
            self.on_archive(items)
        self.log.write(
            "routed",
            action="failed" if failed else "delegated",
            id=key,
            text=text,
            route_confidence=confidence,
        )
        raise StopResponse()

    async def _asleep_turn(self, text: str) -> NoReturn:
        session = self.session
        words = set(re.findall(r"\w+", text.lower().replace("ё", "е")))
        if self.waking:
            reply = MODELS_LOADING
        elif words & self.load_words:
            self.waking = True
            reply = MODELS_LOADING
            self._spawn(self._wake(session))
        else:
            reply = asleep_text(self.wake_word)
        try:
            self._say_code(session, reply)
        except RuntimeError:
            pass
        raise StopResponse()

    async def _wake(self, session: AgentSession[Any]) -> None:
        assert self.models is not None
        try:
            await self.models.load(NAMES)
            self.log.write(
                "models", action="load", by="voice", names=list(NAMES), error=None
            )
            reply = MODELS_LOADED
        except ModelError as error:
            self.log.write(
                "models", action="load", by="voice", names=list(NAMES), error=str(error)
            )
            reply = MODELS_LOAD_FAILED
        finally:
            self.waking = False
        try:
            self._say_code(session, reply)
        except RuntimeError:
            pass

    async def _requests(self) -> list[tuple[Event, Task]]:
        if self.delegation is None:
            return []
        found: list[tuple[Event, Task]] = []
        for event in await self.delegation.repo.list_events(open_only=True):
            task = await self._open_task(event)
            if task is not None:
                found.append((event, task))
        return found

    async def _quiet(self) -> bool:
        mark = self.spoke_at
        while True:
            if self.user_speaking or self.spoke_at > mark:
                return False
            since = max(self.quiet_at, self.final_at)
            timeout = self.action_silence_s - (self.clock() - since)
            if timeout <= 0:
                return True
            try:
                await asyncio.wait_for(self.user_changed.wait(), timeout=timeout)
            except TimeoutError:
                pass

    async def _open_stream(self, pairs: list[tuple[Event, Task]]) -> None:
        ids = [event.id for event, _ in pairs if event.id is not None]
        self.stream = Stream(queue=ids, total=len(ids), number=1, said="")
        self.stream_closed.clear()
        self.stream_said = None
        self.stream_read = None
        self.log.write("approval_stream", action="open", event_ids=ids)
        event, task = pairs[0]
        self._stream_say(
            reading_text(waiting_of(event, task), 1, len(ids)), reading=True
        )

    def _stream_say(self, text: str, *, reading: bool) -> None:
        assert self.stream is not None
        handle = self._say_code(self.session, text)
        self.stream.said = text
        self.stream_said = handle
        if reading:
            self.stream_read = handle

    def _stream_close(self, text: str | None) -> None:
        if text is not None:
            self._say_code(self.session, text)
        self.stream = None
        self.stream_closed.set()
        self.log.write("approval_stream", action="close", text=text)

    async def _stream_next(self, said: str | None) -> None:
        stream = self.stream
        assert stream is not None
        pairs = {
            event.id: (event, task)
            for event, task in await self._requests()
            if event.id is not None
        }
        if self.stream is not stream:
            return
        stream.queue = [id for id in stream.queue[1:] if id in pairs]
        if stream.queue:
            stream.number += 1
            event, task = pairs[stream.queue[0]]
            text = reading_text(waiting_of(event, task), stream.number, stream.total)
            self._stream_say(" ".join(filter(None, [said, text])), reading=True)
            return
        closing = EXIT_TEXT if pairs else EMPTY_TEXT
        self._stream_close(" ".join(filter(None, [said, closing])))

    async def _stream_prune(self) -> None:
        stream = self.stream
        if stream is None:
            return
        live = {event.id for event, _ in await self._requests()}
        if self.stream is not stream or not stream.queue:
            return
        current = stream.queue[0]
        if stream.busy:
            stream.queue = [current] + [id for id in stream.queue[1:] if id in live]
            return
        stream.queue = [id for id in stream.queue if id in live]
        if current not in live:
            self.log.write("approval_stream", action="gone", event_id=current)
            self._stream_close(None)

    async def _stream_turn(self, message: llm.ChatMessage) -> bool:
        stream = self.stream
        assert stream is not None
        self.passed = []
        text = message.text_content or ""
        pairs: dict[int, tuple[Event, Task]] = {
            event.id: (event, task)
            for event, task in await self._requests()
            if event.id is not None
        }
        if self.stream is not stream:
            return False
        current = stream.queue[0]
        stream.queue = [id for id in stream.queue if id in pairs]
        if current not in pairs:
            self.log.write(
                "approval_stream", action="gone", event_id=current, text=text
            )
            if not stream.queue:
                self._stream_close(None)
                return False
            stream.queue.insert(0, current)
            stream.confirming = False
            await self._stream_next(None)
            raise StopResponse()
        result: Sorted | DecisionFailure = DecisionFailure("disabled", 0)
        if self.sorter is not None:
            _, result = await self._sort(
                text, "stream", speaking=False, ask="stream", agent_last=stream.said
            )
            if self.stream is not stream:
                return False
        if not isinstance(result, Sorted) or result.move is None:
            reason = result.reason if isinstance(result, DecisionFailure) else "move"
            self.log.write(
                "approval_stream",
                action="failed",
                event_id=current,
                text=text,
                reason=reason,
            )
            self._stream_close(FAILED_TEXT)
            raise StopResponse()
        event, task = pairs[current]
        read = (
            self.stream_read is not None
            and self.stream_read.done()
            and not self.stream_read.interrupted
        )
        heard = (
            self.stream_said is not None
            and self.stream_said.done()
            and not self.stream_said.interrupted
        )
        action = step(
            stream,
            result.move,
            result.move_confidence,
            event.danger or Danger.HIGH,
            self.thresholds,
            read=read,
            heard=heard,
        )
        if action != "confirm":
            stream.confirming = False
        row: dict[str, object] = {
            "event_id": current,
            "text": text,
            "move": result.move,
            "confidence": result.move_confidence,
            "read": read,
            "heard": heard,
        }
        if action in ("approve", "deny"):
            if not await self._quiet():
                self.log.write("approval_stream", action="resumed", **row)
                raise StopResponse()
            if self.stream is not stream:
                return False
            error = await self._decide(
                event, task, "once" if action == "approve" else "deny"
            )
            self.log.write("approval_stream", action=action, error=error, **row)
            said = {
                None: APPROVED_TEXT if action == "approve" else DENIED_TEXT,
                APPROVAL_GONE: GONE_TEXT,
            }.get(error, SEND_FAILED_TEXT)
            await self._stream_next(said)
            raise StopResponse()
        if action == "ask":
            started = time.monotonic()
            answer = await self._ask_model(event, task, text)
            if self.stream is not stream:
                return False
            row["ms"] = round((time.monotonic() - started) * 1000)
            self.log.write("approval_stream", action=action, **row)
            self._stream_say(f"{answer} {ASK_AGAIN}", reading=False)
            raise StopResponse()
        self.log.write("approval_stream", action=action, **row)
        waiting = waiting_of(event, task)
        if action == "confirm":
            stream.confirming = True
            self._stream_say(confirm_text(waiting), reading=False)
        elif action == "skip":
            await self._stream_next(None)
        elif action == "repeat":
            self._stream_say(
                reading_text(waiting, stream.number, stream.total), reading=True
            )
        elif action == "unclear":
            self._stream_say(UNCLEAR_TEXT, reading=False)
        elif action == "exit":
            self._stream_close(EXIT_TEXT)
        else:
            self._stream_close(None)
            return True
        raise StopResponse()

    async def _ask_model(self, event: Event, task: Task, question: str) -> str:
        model = self.session.llm
        if not isinstance(model, llm.LLM):
            return ASK_FAILED
        approval = task.approval or {}
        ctx = llm.ChatContext.empty()
        ctx.add_message(
            role="system",
            content=ask_prompt(
                clip(task.text, APPROVAL_LIMIT),
                describe(approval.get("description")),
                approval.get("command"),
                event.danger or Danger.HIGH,
            ),
        )
        ctx.add_message(role="user", content=question)
        parts: list[str] = []
        try:
            async with asyncio.timeout(ASK_TIMEOUT_S):
                async with model.chat(chat_ctx=ctx) as stream:
                    async for chunk in stream:
                        if chunk.delta is not None and chunk.delta.content:
                            parts.append(chunk.delta.content)
        except Exception:
            logging.getLogger("voca.tasks").warning("ask failed", exc_info=True)
            return ASK_FAILED
        text, rest, inside = scan("".join(parts), False)
        return clip(text if inside else text + rest) or ASK_FAILED

    async def _decide(self, event: Event, task: Task, choice: Choice) -> str | None:
        assert self.delegation is not None
        key = task.tool_call_id
        approval = task.approval or {}
        try:
            await self.delegation.approve(key, choice, expected=task.approval)
        except (ApprovalNotActive, TaskNotFound):
            await self._approval_failed(key, APPROVAL_GONE)
            return APPROVAL_GONE
        except DelegationError:
            await self._approval_failed(key, APPROVAL_FAILED)
            return APPROVAL_FAILED
        self.answered[key] = event.request_id
        output: dict[str, Any] = {
            "id": short_id(key),
            "event": "approved" if choice == "once" else "denied",
            "by": "voice",
            "request": describe(approval.get("description")),
            "итог": "разрешён голосом" if choice == "once" else "отклонён голосом",
        }
        if choice == "deny":
            output["note"] = DENIED_NOTE
        await self._fact("list_tasks", {}, output)
        self._task_row(task, approval=choice, by="voice")
        return None

    async def _approval_failed(self, key: str, error: str) -> None:
        await self._fact(
            "list_tasks",
            {},
            {
                "id": short_id(key),
                "event": "approval_failed",
                "by": "voice",
                "error": error,
            },
            is_error=True,
        )

    def on_component_error(self, component: str) -> None:
        text = refusal(component, tts_down=self.cards.components["tts"] == "down")
        if text is not None:
            self._say_code(self.session, text)

    async def _send(
        self,
        key: str,
        text: str,
        input: str | None = None,
        agent: str | None = None,
    ) -> Task:
        assert self.delegation is not None
        self.in_tool.add(key)
        try:
            found = await self.delegation.delegate(key, text, input, agent)
        except Unavailable:
            await self.delegation.mark_delivered(key)
            raise
        finally:
            self.in_tool.discard(key)
        if found.is_open and found.status != TaskStatus.QUEUED:
            self._spawn(self.delegation.watch(key))
            self._spawn(self.delegation.follow(key))
        else:
            self.enqueue(found)
        return found

    @function_tool
    async def delegate(self, context: RunContext[Any], task: str) -> llm.ToolResult:
        """Поручить работу основному агенту Hermes: код, репозитории, файлы, серверы, логи, исследования, длинные тексты и всё, что требует времени. task — полная формулировка поручения по-русски."""
        return await self._delegate(context, task, None)

    async def _delegate(
        self, context: RunContext[Any], task: str, agent: str | None
    ) -> llm.ToolResult:
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        key = context.function_call.call_id
        if not await self._hold(context.speech_handle):
            output = {"id": short_id(key), "event": "not_sent"}
            return llm.ToolResult(
                json.dumps(output, ensure_ascii=False), reply_required=False
            )
        try:
            await self._send(key, task, None, agent)
        except Unavailable:
            raise ToolError(DELEGATE_UNAVAILABLE) from None
        spoken = False
        if self.speaker is not None:
            try:
                self._say_code(self.speaker, submitted_text(task))
                spoken = True
            except RuntimeError:
                pass
        if not spoken:
            logging.getLogger("voca.tasks").warning(
                "delegation acknowledgement not spoken: %s", key
            )
        output = {"id": short_id(key), "event": "submitted"}
        return llm.ToolResult(
            json.dumps(output, ensure_ascii=False), reply_required=not spoken
        )

    @function_tool
    async def skill_write(
        self,
        context: RunContext[Any],
        op: str,
        name: str | None = None,
        request: str | None = None,
    ) -> llm.ToolResult:
        """Создать, поправить или удалить скилл агента. op: create — новый скилл по просьбе request из только что сделанного в разговоре; update — поправить скилл агента name по просьбе request; remove — удалить скилл агента name. Создание и правка идут в фоне: о готовом скилле агент скажет сам. Системные скиллы не меняются."""
        if op not in ("create", "update", "remove"):
            raise ToolError(SKILL_OP_UNKNOWN.format(op=op))
        if self.skills is None:
            raise ToolError(SKILLS_UNAVAILABLE)
        if op != "remove":
            if self.delegation is None:
                raise ToolError(SKILL_NEEDS_HERMES)
            if self.skill_model is None:
                raise ToolError(SKILLS_UNAVAILABLE)
            if not (request or "").strip():
                raise ToolError(SKILL_REQUEST_NEEDED)
        if op != "create":
            if not name or not NAME.fullmatch(name) or name == AGENT_DIR:
                raise ToolError(SKILL_NAME_NEEDED)
            if self.skills.is_system(name):
                raise ToolError(SKILL_SYSTEM)
            if not self.skills.agent_file(name).is_file():
                raise ToolError(SKILL_UNKNOWN)
        if not await self._hold(context.speech_handle):
            return llm.ToolResult(
                json.dumps({"op": op, "event": "not_sent"}, ensure_ascii=False),
                reply_required=False,
            )
        if self.skill_job is not None and (
            op != "remove" or self.skill_job.name == name
        ):
            raise ToolError(SKILL_BUSY)
        if op == "remove":
            assert name is not None
            try:
                self.skills.remove(name)
            except OSError:
                raise ToolError(SKILL_REMOVE_FAILED) from None
            self.log.write("skill_removed", name=name)
            output = {"ok": True, "op": "remove", "name": name}
            return llm.ToolResult(
                json.dumps(output, ensure_ascii=False), reply_required=True
            )
        assert request is not None
        items = [
            item
            for item in records(self.chat_ctx.copy())
            if not (item.kind == "message" and item.role in KEPT_ROLES)
        ][-self.skill_context_items :]
        tools = [
            (tool.info.name, tool.info.description or "")
            for tool in self.tools
            if isinstance(tool, llm.FunctionTool)
        ]
        current: str | None = None
        sha: str | None = None
        if op == "update":
            assert name is not None
            try:
                current, sha = self.skills.current(name)
            except (OSError, UnicodeDecodeError):
                raise ToolError(SKILL_UNKNOWN) from None
        prompt = writer_prompt(
            request,
            render(items),
            tools,
            self.skills.taken(),
            self.skills.limits,
            current,
            name,
        )
        target = name if op == "update" else None
        key = f"{SKILL_KEY}{uuid.uuid4().hex[:8]}"
        self.skill_job = SkillJob(op, target)
        self._spawn(self._write_skill(key, op, target, prompt, sha))
        self.log.write("skill_started", op=op, name=target)
        spoken = False
        if self.speaker is not None:
            try:
                self._say_code(self.speaker, writing_text(request))
                spoken = True
            except RuntimeError:
                pass
        if not spoken:
            logging.getLogger("voca.tasks").warning(
                "skill acknowledgement not spoken: %s", key
            )
        output = {"ok": True, "op": op, "event": "started"}
        return llm.ToolResult(
            json.dumps(output, ensure_ascii=False), reply_required=not spoken
        )

    async def _write_skill(
        self, key: str, op: str, name: str | None, prompt: str, sha: str | None
    ) -> None:
        assert self.skills is not None and self.skill_model is not None
        started = time.monotonic()

        def ms() -> int:
            return round((time.monotonic() - started) * 1000)

        written: Written | None = None
        reason = ""
        detail = ""
        answered = False
        try:
            result = await self.skill_model.summarize(prompt)
            answered = True
            if isinstance(result, Failure):
                reason = result.reason
            else:
                parsed = parse_written(
                    result.body, self.skills.limits, self.skills.taken(), name
                )
                if isinstance(parsed, Written):
                    try:
                        self.skills.write(parsed.name, parsed.text, sha)
                        written = parsed
                    except SkillTaken:
                        reason = "taken"
                    except SkillChanged:
                        reason = "changed"
                    except OSError:
                        reason = "write"
                else:
                    reason, detail = parsed.reason, parsed.detail
        except asyncio.CancelledError:
            self.log.write("skill_failed", op=op, reason="cancelled", ms=ms())
            raise
        except Exception:
            logging.getLogger("voca.tasks").exception("skill writer failed: %s", key)
            written = None
            reason = "write" if answered else "error"
        finally:
            self.skill_job = None
        if written is not None:
            self.log.write("skill_written", op=op, name=written.name, ms=ms())
            outcome = SkillOutcome(
                op,
                written.name,
                True,
                ready_text(written.name, written.description),
                {
                    "event": "written",
                    "op": op,
                    "name": written.name,
                    "description": written.description,
                },
            )
        else:
            self.log.write("skill_failed", op=op, reason=reason, ms=ms())
            text = failure_text(reason, detail)
            outcome = SkillOutcome(
                op,
                name,
                False,
                text,
                {"event": "failed", "op": op, "reason": reason, "text": text},
            )
        self.skill_outcomes[key] = outcome
        self._put(key)

    @function_tool
    async def list_tasks(self) -> str:
        """Показать поручения Hermes: открытые и последние завершённые, статус, ждёт ли подтверждения, краткий результат, вопрос Hermes, который ждёт ответа (question), что поручение делает сейчас (now). Вызывай, когда спрашивают о поручениях."""
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        found = await self.delegation.repo.list_open()
        closed = [
            task for task in await self.delegation.repo.list_all() if not task.is_open
        ]
        found.extend(closed[:RECENT_LIMIT])
        denied = await self._denied()
        tasks = []
        for task in found:
            view = task_view(task, task.tool_call_id in denied)
            if task.is_open:
                now = now_of(await self.delegation.repo.list_steps(task.tool_call_id))
                if now is not None:
                    view["now"] = now
            tasks.append(view)
        return json.dumps({"tasks": tasks}, ensure_ascii=False)

    @function_tool
    async def task_status(self, id: str | None = None) -> str:
        """Подробно об одном идущем поручении Hermes: что делается сейчас, последние шаги, сколько идёт. id — из list_tasks; можно не указывать, если поручение одно."""
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        task = await self._pick_task(id, lambda task: True)
        steps = await self.delegation.repo.list_steps(task.tool_call_id)
        now = self.delegation.clock()
        view = task_view(task, task.tool_call_id in await self._denied())
        current = now_of(steps)
        if current is not None:
            view["now"] = current
        view["elapsed_s"] = max(0, round(now - task.created_at))
        view["steps"] = [step_view(step, now) for step in steps]
        return json.dumps(view, ensure_ascii=False)

    @function_tool
    async def list_notifications(self) -> str:
        """Показать незакрытые события Hermes по порядку поступления: запросы подтверждения с уровнем опасности, вопросы Hermes, результаты и сбои, которые ещё не прозвучали до конца. Вызывай, когда спрашивают, что пришло от Hermes."""
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        now = self.delegation.clock()
        notifications = []
        for event in await self.delegation.repo.list_events(open_only=True):
            task = await self.delegation.repo.get(event.tool_call_id)
            if task is None:
                continue
            notifications.append(notification_view(event, task, now))
        return json.dumps({"notifications": notifications}, ensure_ascii=False)

    @function_tool
    async def cancel_task(self, id: str | None = None) -> str:
        """Отменить поручение Hermes. id — из list_tasks; можно не указывать, если поручение одно."""
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        task = await self._pick_task(id, lambda task: True)
        key = task.tool_call_id
        self.in_tool.add(key)
        try:
            final = await self.delegation.cancel(key)
        except TaskNotOpen:
            raise ToolError(TASK_CLOSED) from None
        except DelegationError:
            raise ToolError(ACTION_FAILED) from None
        finally:
            self.in_tool.discard(key)
        return json.dumps(task_view(final), ensure_ascii=False)

    async def _answering(self) -> bool:
        if self.delegation is None:
            return False
        found = await self.delegation.repo.list_open()
        return any(task.status == TaskStatus.WAITING_ANSWER for task in found)

    @function_tool
    async def steer_task(self, text: str, id: str | None = None) -> str:
        """Уточнить идущее поручение Hermes (status running): text — уточнение пользователя по-русски. На вопросы Hermes (waiting_answer) не отвечает: их передаёт агент."""
        if self.delegation is None:
            raise ToolError(DELEGATE_UNAVAILABLE)
        found = await self.delegation.repo.list_open()
        asking = [task for task in found if task.status == TaskStatus.WAITING_ANSWER]
        named = [task for task in asking if id and task.tool_call_id.startswith(id)]
        if named:
            self._refuse_answer(named)
        if found and not any(task.status in STEERABLE for task in found):
            if asking:
                self._refuse_answer(asking)
            raise ToolError(NOT_STEERABLE)
        task = await self._pick_task(
            id, lambda task: task.status in STEERABLE, NOT_STEERABLE
        )
        try:
            await self.delegation.steer_running(task.tool_call_id, text)
        except NotSteerable:
            raise ToolError(NOT_STEERABLE) from None
        except DelegationError:
            raise ToolError(ACTION_FAILED) from None
        output = {
            "id": short_id(task.tool_call_id),
            "event": "steered",
            "accepted": True,
        }
        return json.dumps(output, ensure_ascii=False)

    @function_tool
    async def unload_models(
        self, context: RunContext[Any], model: str | None = None
    ) -> llm.ToolResult:
        """Выгрузить модели из памяти, когда пользователь просит выгрузить модели или освободить память. model — llm, decision, asr или tts; не указывай, чтобы выгрузить все. Ничего не говори до и после вызова: агент скажет сам. После выгрузки llm ты не отвечаешь, пока пользователь не скажет слово загрузки."""
        if self.models is None:
            raise ToolError(MODELS_UNAVAILABLE)
        try:
            names = resolve([model] if model else [])
        except UnknownModel:
            raise ToolError(MODEL_UNKNOWN) from None
        handle = self._say_code(
            context.session, MODELS_UNLOADING, allow_interruptions=False
        )
        self._spawn(self._unload_after(context.session, handle, names))
        output = {"event": "unloading", "models": list(names)}
        return llm.ToolResult(
            json.dumps(output, ensure_ascii=False), reply_required=False
        )

    async def _unload_after(
        self,
        session: AgentSession[Any],
        handle: SpeechHandle,
        names: tuple[str, ...],
    ) -> None:
        assert self.models is not None
        await handle.wait_for_playout()
        try:
            await self.models.unload(names)
        except ModelError as error:
            self.log.write(
                "models",
                action="unload",
                by="tool",
                names=list(names),
                error=str(error),
            )
            try:
                self._say_code(session, MODELS_UNLOAD_FAILED)
            except RuntimeError:
                pass
            return
        self.log.write(
            "models", action="unload", by="tool", names=list(names), error=None
        )

    @function_tool
    async def load_models(self, model: str | None = None) -> str:
        """Загрузить выгруженные модели обратно: model — llm, decision, asr или tts; не указывай, чтобы загрузить все. Скажи пользователю, что загружено, по ответу инструмента."""
        if self.models is None:
            raise ToolError(MODELS_UNAVAILABLE)
        try:
            names = resolve([model] if model else [])
        except UnknownModel:
            raise ToolError(MODEL_UNKNOWN) from None
        try:
            states = await self.models.load(names)
        except ModelError as error:
            self.log.write(
                "models", action="load", by="tool", names=list(names), error=str(error)
            )
            raise ToolError(MODELS_FAILED) from None
        self.log.write(
            "models", action="load", by="tool", names=list(names), error=None
        )
        return json.dumps(view(states), ensure_ascii=False)

    @function_tool
    async def mute_microphone(self, context: RunContext[Any]) -> llm.ToolResult:
        """Выключить микрофон браузера, когда пользователь просит выключить или заглушить микрофон. Ничего не говори до и после вызова: агент скажет сам. Включить микрофон голосом нельзя: только кнопкой на странице."""
        if self.browser is None:
            raise ToolError(BROWSER_UNAVAILABLE)
        try:
            await self.browser.mute()
        except BrowserError as error:
            raise ToolError(str(error)) from None
        self._say_code(context.session, MICROPHONE_OFF)
        output = {"event": "microphone_off"}
        return llm.ToolResult(
            json.dumps(output, ensure_ascii=False), reply_required=False
        )

    @function_tool
    async def leave_room(self, context: RunContext[Any]) -> llm.ToolResult:
        """Отключить браузер пользователя от разговора, когда пользователь просит отключиться или завершить разговор. Ничего не говори до и после вызова: агент скажет сам."""
        if self.browser is None:
            raise ToolError(BROWSER_UNAVAILABLE)
        if not self.browser.connected():
            raise ToolError(NOT_LINKED)
        handle = self._say_code(context.session, LEAVING, allow_interruptions=False)
        self._spawn(self._leave_after(context.session, handle))
        output = {"event": "leaving"}
        return llm.ToolResult(
            json.dumps(output, ensure_ascii=False), reply_required=False
        )

    async def _leave_after(
        self, session: AgentSession[Any], handle: SpeechHandle
    ) -> None:
        assert self.browser is not None
        await handle.wait_for_playout()
        try:
            await self.browser.leave()
        except BrowserError as error:
            logging.getLogger("voca.browser").warning("leave failed: %s", error)
            try:
                self._say_code(session, LEAVE_FAILED)
            except RuntimeError:
                pass

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncGenerator[llm.ChatChunk | str | FlushSentinel]:
        turn = turn_state(chat_ctx)
        asked = model_settings.tool_choice
        if turn.calls >= CALL_LIMIT and model_settings.tool_choice != "none":
            model_settings = replace(model_settings, tool_choice="none")
            self.log.write("tool_limit", calls=turn.calls, dropped=[])
        spoke = False
        stream = Agent.default.llm_node(self, chat_ctx, tools, model_settings)
        async for item in self._llm_attempt(stream, tools, model_settings, turn):
            spoke = spoke or answered(item)
            yield item
        if spoke:
            return
        if self.complete is not None:
            plain = self._plain(chat_ctx, tools, model_settings)
            async for item in self._llm_attempt(plain, tools, model_settings, turn):
                spoke = spoke or answered(item)
                yield item
            self.log.write("llm_retry", reason="empty", recovered=spoke, plain=True)
            if spoke:
                return
        if asked != "none":
            yield EMPTY_REPLY

    async def _plain(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncGenerator[llm.ChatChunk]:
        assert self.complete is not None
        try:
            yield await self.complete(chat_ctx, tools, model_settings.tool_choice)
        except APIError:
            logging.getLogger("voca.llm").warning("plain retry failed", exc_info=True)

    async def _llm_attempt(
        self,
        source: AsyncIterable[llm.ChatChunk | str | FlushSentinel],
        tools: list[llm.Tool],
        model_settings: ModelSettings,
        turn: TurnState,
    ) -> AsyncGenerator[llm.ChatChunk | str | FlushSentinel]:
        known = frozenset(t.id for t in tools if isinstance(t, llm.FunctionTool))
        names: frozenset[str] = (
            frozenset()
            if model_settings.tool_choice == "none"
            else frozenset(t.id for t in tools if isinstance(t, llm.FunctionTool))
        )
        left = CALL_LIMIT - turn.calls
        buffer = ""
        inside = False
        held = ""
        said = ""
        async for item in source:
            if isinstance(item, str):
                content = item
                native: list[llm.FunctionToolCall] = []
                usage = None
                chunk_id = "text"
                role: llm.ChatRole | None = "assistant"
            elif isinstance(item, llm.ChatChunk) and item.delta is not None:
                content = item.delta.content or ""
                native = list(item.delta.tool_calls)
                usage = item.usage
                chunk_id = item.id
                role = item.delta.role
            else:
                yield item
                continue
            text, buffer, inside = scan(buffer + content, inside)
            text, held, found = scan_calls(held + text, known)
            calls = native[: max(left, 0)]
            dropped = [call.name for call in native[len(calls) :]]
            left -= len(calls)
            if dropped:
                self.log.write("tool_limit", calls=CALL_LIMIT, dropped=dropped)
            executed = self._text_calls(found, names, left)
            left -= len(executed)
            calls += executed
            text, said = cut_ids(said + text)
            if isinstance(item, str) and not calls:
                if text:
                    yield text
            elif text or calls or usage is not None:
                yield llm.ChatChunk(
                    id=chunk_id,
                    delta=llm.ChoiceDelta(role=role, content=text, tool_calls=calls),
                    usage=usage,
                )
        rest = held + (buffer if not inside else "")
        text, rest, found = scan_calls(rest, known)
        executed = self._text_calls(found, names, left)
        if executed:
            yield llm.ChatChunk(
                id="text",
                delta=llm.ChoiceDelta(
                    role="assistant", content="", tool_calls=executed
                ),
            )
        said += text + finish_calls(rest, known)
        text = finish_ids(said)
        if text:
            yield text

    def _text_calls(
        self, found: list[TextCall], names: frozenset[str], left: int
    ) -> list[llm.FunctionToolCall]:
        calls: list[llm.FunctionToolCall] = []
        for call in found:
            executed = (
                call.name in names and call.arguments is not None and left > len(calls)
            )
            self.log.write("text_call", name=call.name, executed=executed)
            if executed and call.arguments is not None:
                calls.append(
                    llm.FunctionToolCall(
                        name=call.name,
                        arguments=call.arguments,
                        call_id=f"text_{uuid.uuid4().hex[:16]}",
                    )
                )
        return calls
