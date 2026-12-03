import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from livekit.agents import RunContext, ToolError, llm
from livekit.agents.utils import is_given
from livekit.agents.voice import Agent, ModelSettings

from voca.clientio.cards import CardState
from voca.conversation.agent import VocaAgent
from voca.conversation.instructions import InstructionLoader
from voca.delegation.model import Task, TaskStatus
from voca.delegation.service import DelegationService
from voca.telemetry.jsonl import JsonlLog

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"
USAGE = llm.CompletionUsage(completion_tokens=3, prompt_tokens=900, total_tokens=903)


def make_agent(tmp_path: Path, *, delegation: Any = None) -> VocaAgent:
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
