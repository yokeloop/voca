import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import APIError, RunContext, ToolError, function_tool, llm
from livekit.agents.utils import is_given
from livekit.agents.voice import Agent, ModelSettings

from voca.clientio.cards import CardState
from voca.conversation.agent import EMPTY_REPLY, Complete, VocaAgent, turn_state
from voca.conversation.instructions import InstructionLoader
from voca.delegation.model import Task, TaskStatus
from voca.delegation.service import DelegationService
from voca.telemetry.jsonl import JsonlLog

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"
USAGE = llm.CompletionUsage(completion_tokens=3, prompt_tokens=900, total_tokens=903)


def make_agent(
    tmp_path: Path,
    *,
    delegation: Any = None,
    tools: list[llm.Tool] | None = None,
    complete: Complete | None = None,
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
        complete=complete,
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

    async def delegate(
        self,
        key: str,
        text: str,
        input: str | None = None,
        agent: str | None = None,
    ) -> Task:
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


def user_ctx(*texts: str) -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content="Ты — VOCA.")
    for text in texts:
        ctx.add_message(role="user", content=text)
    return ctx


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
    assert text_of(out) == EMPTY_REPLY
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
    assert text_of(out) == EMPTY_REPLY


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


def test_call_id_cut_across_chunks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_node(
        monkeypatch,
        tmp_path,
        [content_chunk("Задача call_c1"), content_chunk("3 готова.")],
    )
    assert text_of(out) == "Задача готова."


def test_kstati_reaches_speech(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_node(monkeypatch, tmp_path, [content_chunk("Кстати, задача готова.")])
    assert text_of(out) == "Кстати, задача готова."
    assert rows_of(tmp_path, "opener_cut") == []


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
        "mute_microphone",
        "leave_room",
        "skill_write",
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


Plain = llm.ChatChunk | Exception


def run_attempts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stream: list[llm.ChatChunk | str],
    plain: Plain | None,
    settings: ModelSettings | None = None,
    tools: list[llm.Tool] | None = None,
    ctx: llm.ChatContext | None = None,
) -> tuple[list[llm.ChatChunk | str], list[Any]]:
    asked: list[Any] = []

    async def fake(
        agent: Agent, chat_ctx: Any, tools: Any, model_settings: Any
    ) -> AsyncIterator[llm.ChatChunk | str]:
        for item in stream:
            yield item

    async def complete(
        chat_ctx: llm.ChatContext, tools: list[llm.Tool], tool_choice: Any
    ) -> llm.ChatChunk:
        asked.append(tool_choice)
        if isinstance(plain, Exception):
            raise plain
        assert plain is not None
        return plain

    monkeypatch.setattr(Agent.default, "llm_node", fake)
    agent = make_agent(tmp_path, complete=None if plain is None else complete)

    async def main() -> list[llm.ChatChunk | str]:
        node = agent.llm_node(
            ctx or user_ctx("Который час?"), tools or [], settings or ModelSettings()
        )
        assert isinstance(node, AsyncIterable)
        return [item async for item in node]

    out = asyncio.run(main())
    agent.log.close()
    return out, asked


def retries_of(tmp_path: Path) -> list[tuple[str, bool, bool]]:
    return [
        (row["reason"], row["recovered"], row["plain"])
        for row in rows_of(tmp_path, "llm_retry")
    ]


def native_chunk(*names: str) -> llm.ChatChunk:
    return llm.ChatChunk(
        id="p",
        delta=llm.ChoiceDelta(
            role="assistant",
            tool_calls=[
                llm.FunctionToolCall(name=name, arguments="{}", call_id=f"n{n}")
                for n, name in enumerate(names, 1)
            ],
        ),
    )


def test_empty_turn_retried(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    usage_chunk = llm.ChatChunk(id="c", usage=USAGE)
    out, asked = run_attempts(
        monkeypatch, tmp_path, [usage_chunk], content_chunk("Сейчас 14:35.")
    )
    assert len(asked) == 1
    assert text_of(out) == "Сейчас 14:35."
    assert retries_of(tmp_path) == [("empty", True, True)]


def test_plain_text_call_recovered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, asked = run_attempts(
        monkeypatch,
        tmp_path,
        [],
        content_chunk("<|channel>call:get_time{timezone:null}<tool_call|>"),
        tools=[get_time],
    )
    calls = calls_of(out)
    assert [(call.name, call.arguments) for call in calls] == [
        ("get_time", '{"timezone": null}')
    ]
    assert calls[0].call_id.startswith("text_")
    assert text_of(out) == ""
    assert [
        (row["name"], row["executed"]) for row in rows_of(tmp_path, "text_call")
    ] == [("get_time", True)]
    assert retries_of(tmp_path) == [("empty", True, True)]
    assert not is_given(asked[0])


def test_plain_native_call(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_attempts(
        monkeypatch, tmp_path, [], native_chunk("get_time"), tools=[get_time]
    )
    assert [call.call_id for call in calls_of(out)] == ["n1"]
    assert text_of(out) == ""
    assert retries_of(tmp_path) == [("empty", True, True)]


def test_plain_failure_says_phrase(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, asked = run_attempts(
        monkeypatch, tmp_path, [], APIError("peg-gemma4"), tools=[get_time]
    )
    assert len(asked) == 1
    assert text_of(out) == EMPTY_REPLY
    assert retries_of(tmp_path) == [("empty", False, True)]


def test_plain_empty_says_phrase(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_attempts(
        monkeypatch, tmp_path, [], content_chunk(""), tools=[get_time]
    )
    assert text_of(out) == EMPTY_REPLY
    assert retries_of(tmp_path) == [("empty", False, True)]


def test_plain_empty_silent_when_tool_choice_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, asked = run_attempts(
        monkeypatch,
        tmp_path,
        [],
        APIError("peg-gemma4"),
        settings=ModelSettings(tool_choice="none"),
    )
    assert asked == ["none"]
    assert text_of(out) == ""
    assert retries_of(tmp_path) == [("empty", False, True)]


def test_plain_keeps_call_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ctx = user_ctx("Который час?")
    for n in range(1, 5):
        add_pair(ctx, f"c{n}", "get_time")
    out, asked = run_attempts(
        monkeypatch,
        tmp_path,
        [],
        native_chunk("get_time"),
        tools=[get_time],
        ctx=ctx,
    )
    assert asked == ["none"]
    assert calls_of(out) == []
    assert text_of(out) == EMPTY_REPLY
    assert [row["dropped"] for row in rows_of(tmp_path, "tool_limit")] == [
        [],
        ["get_time"],
    ]
    assert retries_of(tmp_path) == [("empty", False, True)]


def test_plain_cuts_ids(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, _ = run_attempts(
        monkeypatch, tmp_path, [], content_chunk("Задача call_c13 готова.")
    )
    assert text_of(out) == "Задача готова."


def test_call_not_retried(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out, asked = run_attempts(
        monkeypatch,
        tmp_path,
        [native_chunk("get_time")],
        content_chunk("Сейчас 14:35."),
        tools=[get_time],
    )
    assert asked == []
    assert len(calls_of(out)) == 1
    assert rows_of(tmp_path, "llm_retry") == []


def test_cut_markup_counts_as_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, asked = run_attempts(
        monkeypatch,
        tmp_path,
        [content_chunk("set_timer{minutes:5}")],
        content_chunk("Сейчас 14:35."),
        tools=[get_time],
    )
    assert len(asked) == 1
    assert text_of(out) == "Сейчас 14:35."
    assert retries_of(tmp_path) == [("empty", True, True)]


def test_empty_without_complete_says_phrase(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out, _ = run_attempts(monkeypatch, tmp_path, [], None, tools=[get_time])
    assert text_of(out) == EMPTY_REPLY
    assert rows_of(tmp_path, "llm_retry") == []
