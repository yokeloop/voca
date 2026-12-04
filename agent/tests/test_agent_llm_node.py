import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import RunContext, ToolError, function_tool, llm
from livekit.agents.utils import is_given
from livekit.agents.voice import Agent, ModelSettings

from voca.clientio.cards import CardState
from voca.conversation.agent import VocaAgent, turn_state
from voca.conversation.instructions import InstructionLoader
from voca.delegation.model import Task, TaskStatus
from voca.delegation.service import DelegationService
from voca.telemetry.jsonl import JsonlLog

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"
USAGE = llm.CompletionUsage(completion_tokens=3, prompt_tokens=900, total_tokens=903)


def make_agent(
    tmp_path: Path, *, delegation: Any = None, tools: list[llm.Tool] | None = None
) -> VocaAgent:
    loader = InstructionLoader(EXAMPLE)
    instructions = loader.load()
    return VocaAgent(
        loader=loader,
        instructions=instructions,
        log=JsonlLog(tmp_path / "events.jsonl", session="t"),
        cards=CardState(instructions),
        ctx_high=9830,
        ctx_low=6553,
        delegation=cast(DelegationService | None, delegation),
        tools=tools,
    )


def content_chunk(text: str) -> llm.ChatChunk:
    return llm.ChatChunk(id="c", delta=llm.ChoiceDelta(role="assistant", content=text))


def collect(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    items: list[llm.ChatChunk | str],
) -> list[llm.ChatChunk | str]:
    async def fake(
        agent: Agent, chat_ctx: Any, tools: Any, model_settings: Any
    ) -> AsyncIterator[llm.ChatChunk | str]:
        for item in items:
            yield item

    monkeypatch.setattr(Agent.default, "llm_node", fake)

    async def main() -> list[llm.ChatChunk | str]:
        node = make_agent(tmp_path).llm_node(
            llm.ChatContext.empty(), [], ModelSettings()
        )
        assert isinstance(node, AsyncIterable)
        return [item async for item in node]

    return asyncio.run(main())


def text_of(items: list[Any]) -> str:
    parts: list[str] = []
    for item in items:
        if isinstance(item, str):
            parts.append(item)
        elif item.delta is not None and item.delta.content:
            parts.append(item.delta.content)
    return "".join(parts)


def test_tool_call_markup_is_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    usage_chunk = llm.ChatChunk(id="c", usage=USAGE)
    out = collect(
        monkeypatch,
        tmp_path,
        [
            content_chunk("Сейчас <|tool_ca"),
            content_chunk('ll_start|>[delegate(task="x")]<|tool_call_'),
            content_chunk("end|> посмотрю."),
            usage_chunk,
        ],
    )
    assert text_of(out) == "Сейчас  посмотрю."
    assert "<|" not in text_of(out)
    assert usage_chunk in out


def test_cut_stream_tail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out = collect(monkeypatch, tmp_path, [content_chunk("Готово <|tool_c")])
    assert text_of(out) == "Готово <|tool_c"
    out = collect(
        monkeypatch,
        tmp_path,
        [content_chunk("Готово <|tool_call_start|>[delegate(task=")],
    )
    assert text_of(out) == "Готово "


def test_split_claim_is_cut(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out = collect(
        monkeypatch,
        tmp_path,
        [
            content_chunk("Запрос на скрипт отправлен на рас"),
            content_chunk("смотрение. О результате сообщит агент."),
        ],
    )
    assert text_of(out) == "О результате сообщит агент."
    rows = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text().splitlines()
    ]
    cut = [row for row in rows if row["kind"] == "claim_cut"]
    assert [row["text"] for row in cut] == [
        "Запрос на скрипт отправлен на рассмотрение."
    ]


def context(call_id: str) -> RunContext[Any]:
    return cast(
        RunContext[Any],
        SimpleNamespace(
            function_call=SimpleNamespace(call_id=call_id),
            speech_handle=SimpleNamespace(interrupted=False),
        ),
    )


def test_delegate_tool_without_service(tmp_path: Path) -> None:
    agent = make_agent(tmp_path)
    tools = [tool for tool in agent.tools if isinstance(tool, llm.FunctionTool)]
    tool = next(tool for tool in tools if tool.id == "delegate")
    schema = llm.utils.build_legacy_openai_schema(tool)
    assert list(schema["function"]["parameters"]["properties"]) == ["task"]
    with pytest.raises(ToolError, match="Делегирование сейчас недоступно"):
        asyncio.run(agent.delegate(context("call-1"), "x"))


class StubService:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.never = asyncio.Event()

    async def delegate(self, key: str, text: str, input: str | None = None) -> Task:
        self.keys.append(key)
        return Task(key, text, TaskStatus.RUNNING, created_at=0.0, run_id="run_1")

    async def watch(self, key: str) -> Task:
        await self.never.wait()
        raise AssertionError(key)

    async def follow(self, key: str) -> None:
        await self.never.wait()


def test_delegate_tool_accepts(tmp_path: Path) -> None:
    service = StubService()
    agent = make_agent(tmp_path, delegation=service)

    async def main() -> str:
        reply = await agent.delegate(context("call-1"), "x")
        assert service.keys == ["call-1"]
        assert len(agent.background) == 2
        await agent.stop_delegation()
        return str(reply.output)

    assert json.loads(asyncio.run(main())) == {"id": "call-1", "event": "submitted"}


class OpenTasks:
    def __init__(self, tasks: list[Task]) -> None:
        self.tasks = tasks

    async def list_open(self) -> list[Task]:
        return list(self.tasks)


def forced_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ctx: llm.ChatContext,
    *,
    tasks: list[Task] | None = None,
    delegated: bool = True,
    settings: ModelSettings | None = None,
) -> tuple[list[str], Any, list[dict[str, Any]]]:
    seen: dict[str, Any] = {}

    async def fake(
        agent: Agent, chat_ctx: Any, tools: Any, model_settings: Any
    ) -> AsyncIterator[llm.ChatChunk | str]:
        seen["tools"] = tools
        seen["settings"] = model_settings
        yield "Хорошо."

    monkeypatch.setattr(Agent.default, "llm_node", fake)
    delegation = SimpleNamespace(repo=OpenTasks(tasks or [])) if delegated else None
    agent = make_agent(tmp_path, delegation=delegation)

    async def main() -> None:
        node = agent.llm_node(ctx, agent.tools, settings or ModelSettings())
        assert isinstance(node, AsyncIterable)
        async for _ in node:
            pass

    asyncio.run(main())
    agent.log.close()
    events = tmp_path / "events.jsonl"
    rows = (
        [json.loads(line) for line in events.read_text().splitlines()]
        if events.exists()
        else []
    )
    names = [tool.id for tool in seen["tools"] if isinstance(tool, llm.FunctionTool)]
    return names, seen["settings"].tool_choice, rows


def user_ctx(*texts: str) -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content="Ты — VOCA.")
    for text in texts:
        ctx.add_message(role="user", content=text)
    return ctx


def forced_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row["kind"] == "forced"]


def test_explicit_request_forces_delegate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    text = "Попроси Хермеса посмотреть активные задачи"
    names, choice, rows = forced_call(monkeypatch, tmp_path, user_ctx(text))
    assert names == ["delegate"]
    assert choice == "required"
    assert [(row["tool"], row["text"]) for row in forced_rows(rows)] == [
        ("delegate", text)
    ]


def test_running_task_more_forces_steer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    running = Task("call-1", "x", TaskStatus.RUNNING, created_at=0.0)
    names, choice, rows = forced_call(
        monkeypatch,
        tmp_path,
        user_ctx("Попроси его ещё создать b.txt"),
        tasks=[running],
    )
    assert names == ["steer_task"]
    assert choice == "required"
    assert forced_rows(rows)[0]["tool"] == "steer_task"


def test_unanswered_tail_forces_delegate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx(
        "Я же говорю, поставь Ермесу задачу пойти и посмотреть.",
        "какие есть заведенные задачи в суперпродуктивти.",
    )
    names, choice, _ = forced_call(monkeypatch, tmp_path, ctx)
    assert names == ["delegate"]
    assert choice == "required"


def all_tools(tmp_path: Path) -> list[str]:
    agent = make_agent(tmp_path / "all")
    return [tool.id for tool in agent.tools if isinstance(tool, llm.FunctionTool)]


def test_no_force_after_tool_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Попроси Хермеса посмотреть активные задачи")
    ctx.items.append(
        llm.FunctionCall(call_id="c1", name="delegate", arguments='{"task": "x"}')
    )
    ctx.items.append(
        llm.FunctionCallOutput(
            call_id="c1", name="delegate", output="{}", is_error=False
        )
    )
    names, choice, rows = forced_call(monkeypatch, tmp_path, ctx)
    assert names == all_tools(tmp_path)
    assert not is_given(choice)
    assert forced_rows(rows) == []


def test_no_force_with_tool_choice_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names, choice, rows = forced_call(
        monkeypatch,
        tmp_path,
        user_ctx("Попроси Хермеса посмотреть активные задачи"),
        settings=ModelSettings(tool_choice="none"),
    )
    assert names == all_tools(tmp_path)
    assert choice == "none"
    assert forced_rows(rows) == []


def test_no_force_without_delegation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names, choice, rows = forced_call(
        monkeypatch,
        tmp_path,
        user_ctx("Попроси Хермеса посмотреть активные задачи"),
        delegated=False,
    )
    assert names == all_tools(tmp_path)
    assert not is_given(choice)
    assert forced_rows(rows) == []


def test_question_about_hermes_not_forced(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    names, choice, rows = forced_call(
        monkeypatch, tmp_path, user_ctx("Гермес — это кто?")
    )
    assert names == all_tools(tmp_path)
    assert not is_given(choice)
    assert forced_rows(rows) == []


async def _get_time(timezone: str | None = None) -> str:
    return "{}"


async def _get_weather(city: str | None = None) -> str:
    return "{}"


get_time = function_tool(_get_time, name="get_time")
get_weather = function_tool(_get_weather, name="get_weather")


def run_node(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    items: list[llm.ChatChunk | str],
    ctx: llm.ChatContext | None = None,
    tools: list[llm.Tool] | None = None,
    settings: ModelSettings | None = None,
) -> tuple[list[llm.ChatChunk | str], list[ModelSettings]]:
    seen: list[ModelSettings] = []

    async def fake(
        agent: Agent, chat_ctx: Any, tools: Any, model_settings: Any
    ) -> AsyncIterator[llm.ChatChunk | str]:
        seen.append(model_settings)
        for item in items:
            yield item

    monkeypatch.setattr(Agent.default, "llm_node", fake)
    agent = make_agent(tmp_path)

    async def main() -> list[llm.ChatChunk | str]:
        node = agent.llm_node(
            ctx or user_ctx("Привет"), tools or [], settings or ModelSettings()
        )
        assert isinstance(node, AsyncIterable)
        return [item async for item in node]

    out = asyncio.run(main())
    agent.log.close()
    return out, seen


def calls_of(items: list[Any]) -> list[llm.FunctionToolCall]:
    return [
        call
        for item in items
        if isinstance(item, llm.ChatChunk) and item.delta is not None
        for call in item.delta.tool_calls
    ]


def rows_of(tmp_path: Path, kind: str) -> list[dict[str, Any]]:
    events = tmp_path / "events.jsonl"
    if not events.exists():
        return []
    rows = [json.loads(line) for line in events.read_text().splitlines()]
    return [row for row in rows if row["kind"] == kind]


def add_pair(
    ctx: llm.ChatContext, call_id: str, name: str, *, is_error: bool = False
) -> None:
    ctx.items.append(llm.FunctionCall(call_id=call_id, name=name, arguments="{}"))
    ctx.items.append(
        llm.FunctionCallOutput(
            call_id=call_id, name=name, output="{}", is_error=is_error
        )
    )


TOKYO = 'get_time{timezone:<|"|>Asia/Tokyo<|"|>}'


def test_text_call_becomes_tool_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(monkeypatch, tmp_path, [content_chunk(TOKYO)], tools=[get_time])
    calls = calls_of(out)
    assert [(call.name, call.arguments) for call in calls] == [
        ("get_time", '{"timezone": "Asia/Tokyo"}')
    ]
    assert calls[0].call_id.startswith("text_")
    assert text_of(out) == ""
    assert [
        (row["name"], row["executed"]) for row in rows_of(tmp_path, "text_call")
    ] == [("get_time", True)]


def test_text_call_split_across_chunks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parts = ["Секунду. get_ti", 'me{timezone:<|"|>Asia/', 'Tokyo<|"|>}']
    out, _ = run_node(
        monkeypatch, tmp_path, [content_chunk(part) for part in parts], tools=[get_time]
    )
    assert text_of(out).strip() == "Секунду."
    assert len(calls_of(out)) == 1


def test_text_call_unknown_tool_cut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch, tmp_path, [content_chunk("set_timer{minutes:5}")], tools=[get_time]
    )
    assert calls_of(out) == []
    assert text_of(out) == ""
    assert [
        (row["name"], row["executed"]) for row in rows_of(tmp_path, "text_call")
    ] == [("set_timer", False)]


def test_text_call_cut_when_tool_choice_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        ["get_time{}"],
        tools=[get_time],
        settings=ModelSettings(tool_choice="none"),
    )
    assert calls_of(out) == []
    assert text_of(out) == ""


def test_limit_sets_tool_choice_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Который час?")
    for n in range(1, 5):
        add_pair(ctx, f"c{n}", "get_time")
    out, seen = run_node(
        monkeypatch, tmp_path, [content_chunk("get_time{}")], ctx, [get_time]
    )
    assert seen[0].tool_choice == "none"
    assert [row["calls"] for row in rows_of(tmp_path, "tool_limit")] == [4]
    assert calls_of(out) == []
    assert text_of(out) == ""


def test_limit_trims_native_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Погода и время?")
    for n in range(1, 4):
        add_pair(ctx, f"c{n}", "get_time")
    chunk = llm.ChatChunk(
        id="c",
        delta=llm.ChoiceDelta(
            role="assistant",
            tool_calls=[
                llm.FunctionToolCall(name="get_time", arguments="{}", call_id="n1"),
                llm.FunctionToolCall(name="get_weather", arguments="{}", call_id="n2"),
            ],
        ),
    )
    out, seen = run_node(monkeypatch, tmp_path, [chunk], ctx, [get_time, get_weather])
    assert not is_given(seen[0].tool_choice)
    assert [call.call_id for call in calls_of(out)] == ["n1"]
    assert [row["dropped"] for row in rows_of(tmp_path, "tool_limit")] == [
        ["get_weather"]
    ]


def test_facts_not_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ctx = user_ctx("Что с поручениями?")
    for call_id in ("voca_a", "delivery_b", "voca_c", "delivery_d"):
        add_pair(ctx, call_id, "delegate")
    _, seen = run_node(monkeypatch, tmp_path, ["Хорошо."], ctx, [get_time])
    assert not is_given(seen[0].tool_choice)
    assert rows_of(tmp_path, "tool_limit") == []


def test_delegation_claim_cut_without_delegate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch, tmp_path, [content_chunk("Передал Hermes. Сообщу результат.")]
    )
    assert text_of(out) == "Сообщу результат."
    assert [row["text"] for row in rows_of(tmp_path, "claim_cut")] == [
        "Передал Hermes."
    ]


def test_opener_cut(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("Кстати, Hermes зак"), content_chunk("ончил. Логи чистые.")],
    )
    assert text_of(out) == "Hermes закончил. Логи чистые."
    assert [row["text"] for row in rows_of(tmp_path, "opener_cut")] == ["Кстати,"]


def test_opener_cut_without_period(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("Кстати\nДата прививки Джерри не зафиксирована в журнале")],
    )
    assert text_of(out) == "Дата прививки Джерри не зафиксирована в журнале"


def test_opener_kept_in_middle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_node(
        monkeypatch, tmp_path, [content_chunk("Да. Кстати, логи чистые.")]
    )
    assert text_of(out) == "Да. Кстати, логи чистые."
    assert rows_of(tmp_path, "opener_cut") == []


def test_opener_alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("Кстати. "), content_chunk("Логи чистые.")],
    )
    assert text_of(out) == "Логи чистые."


def test_opener_after_cut_claim(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("Передал Hermes. Кстати, сообщу результат.")],
    )
    assert text_of(out) == "Сообщу результат."
    assert len(rows_of(tmp_path, "claim_cut")) == 1
    assert len(rows_of(tmp_path, "opener_cut")) == 1


def test_delegation_claim_kept_after_delegate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Поручи Hermes разобрать логи.")
    add_pair(ctx, "c1", "delegate")
    text = "Передал Hermes. Сообщу результат."
    out, _ = run_node(monkeypatch, tmp_path, [content_chunk(text)], ctx)
    assert text_of(out) == text


def test_failed_delegate_does_not_confirm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Поручи Hermes разобрать логи.")
    add_pair(ctx, "c1", "delegate", is_error=True)
    out, _ = run_node(monkeypatch, tmp_path, [content_chunk("Передал Hermes.")], ctx)
    assert text_of(out) == ""


def test_delivery_does_not_confirm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Что там?")
    add_pair(ctx, "delivery_a", "delegate")
    text = "Поручил Hermes. Hermes передал отчёт."
    out, _ = run_node(monkeypatch, tmp_path, [content_chunk(text)], ctx)
    assert text_of(out) == "Hermes передал отчёт."


def test_turn_state() -> None:
    ctx = user_ctx("Старая реплика")
    add_pair(ctx, "c0", "delegate")
    ctx.add_message(role="user", content="Который час?")
    add_pair(ctx, "c1", "get_time")
    add_pair(ctx, "voca_x", "cancel_task")
    add_pair(ctx, "delivery_y", "delegate")
    add_pair(ctx, "answer_z", "steer_task")
    add_pair(ctx, "route_w", "delegate")
    state = turn_state(ctx)
    assert state.calls == 1
    assert state.confirmed == {"get_time", "cancel_task", "steer_task", "delegate"}
    ctx.items = ctx.items[:-2]
    assert turn_state(ctx).confirmed == {"get_time", "cancel_task", "steer_task"}


def test_agent_takes_own_tools(tmp_path: Path) -> None:
    agent = make_agent(tmp_path, tools=[get_time])
    names = {tool.id for tool in agent.tools if isinstance(tool, llm.FunctionTool)}
    assert names == {
        "get_time",
        "delegate",
        "list_tasks",
        "task_status",
        "list_notifications",
        "cancel_task",
        "steer_task",
        "unload_models",
        "load_models",
    }


def test_paren_call_becomes_tool_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("get_time(timezone="), content_chunk('"Asia/Tokyo")')],
        tools=[get_time],
    )
    assert [(call.name, call.arguments) for call in calls_of(out)] == [
        ("get_time", '{"timezone": "Asia/Tokyo"}')
    ]
    assert text_of(out) == ""


def test_paren_call_cut_when_tool_choice_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        ['Готово. get_time(timezone="Asia/Tokyo")'],
        tools=[get_time],
        settings=ModelSettings(tool_choice="none"),
    )
    assert calls_of(out) == []
    assert text_of(out).strip() == "Готово."
    assert [
        (row["name"], row["executed"]) for row in rows_of(tmp_path, "text_call")
    ] == [("get_time", False)]
