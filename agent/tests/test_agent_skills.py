import asyncio
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from livekit.agents import ToolError, llm

from tests.test_agent_delegate import (
    EXAMPLE,
    FakeSession,
    FakeSummarizer,
    FakeTurn,
    Stand,
    ctx,
    settle,
    until,
)
from voca.clientio.cards import CardState
from voca.conversation.agent import (
    SKILL_BUSY,
    SKILL_KEY,
    SKILL_NAME_NEEDED,
    SKILL_NEEDS_HERMES,
    SKILL_SYSTEM,
    SKILL_UNKNOWN,
    VocaAgent,
)
from voca.conversation.instructions import InstructionLoader
from voca.conversation.skills import SkillLimits, failure_text
from voca.conversation.summarizer import Failure, Summary
from voca.telemetry.jsonl import JsonlLog
from voca.tools.skills import SkillsTool

ALPHA = "---\nname: alpha\ndescription: Альфа: утренняя сводка.\n---\nШаг один.\n"


def skill_text(name: str, description: str = "Описание.", body: str = "Тело.") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}\n"


def skills_dir(tmp_path: Path) -> Path:
    return tmp_path / "instructions" / "skills"


def put_agent_skill(tmp_path: Path, name: str, text: str) -> Path:
    folder = skills_dir(tmp_path) / "agent" / name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(text, encoding="utf-8")
    return path


def skill_rows(events: Path) -> list[dict[str, object]]:
    found = [
        json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()
    ]
    return [row for row in found if str(row["kind"]).startswith("skill_")]


def tasks_ctx() -> llm.ChatContext:
    chat = llm.ChatContext()
    chat.add_message(role="user", content="какие у меня поручения", created_at=1.0)
    chat.insert(
        [
            llm.FunctionCall(
                call_id="w1",
                name="list_tasks",
                arguments="{}",
                created_at=2.0,
            ),
            llm.FunctionCallOutput(
                call_id="w1",
                name="list_tasks",
                output="поручений нет",
                is_error=False,
                created_at=3.0,
            ),
        ]
    )
    chat.add_message(role="assistant", content="Поручений нет.", created_at=4.0)
    chat.add_message(role="user", content="сделай из этого скилл", created_at=5.0)
    return chat


def refused(message: str) -> Any:
    return pytest.raises(ToolError, match=re.escape(message))


def test_create_started_at_once(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 10, 5), hold=True)
        stand = Stand(tmp_path, chat_ctx=tasks_ctx(), skill_model=fake)
        session = FakeSession()
        stand.start(session)
        reply = await asyncio.wait_for(
            stand.agent.skill_write(ctx("c1"), "create", request="утренняя сводка"),
            1,
        )
        assert json.loads(reply.output) == {
            "ok": True,
            "op": "create",
            "event": "started",
        }
        assert reply.reply_required is False
        assert session.calls[0][0] == (
            "Составляю скилл: «утренняя сводка». Скажу, когда будет готов."
        )
        assert skill_rows(stand.events) == [
            {
                **skill_rows(stand.events)[0],
                "kind": "skill_started",
                "op": "create",
                "name": None,
            }
        ]
        await until(lambda: len(fake.prompts) == 1)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_writer_prompt_from_snapshot(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 10, 5), hold=True)
        stand = Stand(tmp_path, chat_ctx=tasks_ctx(), skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="утренняя сводка")
        await until(lambda: len(fake.prompts) == 1)
        prompt = fake.prompts[0]
        assert "утренняя сводка" in prompt
        assert "[ВЫЗОВ w1]: list_tasks({})" in prompt
        assert "[РЕЗУЛЬТАТ w1]: поручений нет" in prompt
        assert "delegate — " in prompt
        assert "morning-brief" in prompt.split("занятые имена:")[1].splitlines()[0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_writer_snapshot_skips_system(tmp_path: Path) -> None:
    async def main() -> None:
        chat = tasks_ctx()
        chat.insert(
            llm.ChatMessage(
                role="system", content=["СЕКРЕТНЫЕ ИНСТРУКЦИИ"], created_at=0.5
            )
        )
        fake = FakeSummarizer(Summary(ALPHA, 10, 5), hold=True)
        stand = Stand(tmp_path, chat_ctx=chat, skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: len(fake.prompts) == 1)
        assert "СЕКРЕТНЫЕ ИНСТРУКЦИИ" not in fake.prompts[0]
        assert "[ВЫЗОВ w1]: list_tasks({})" in fake.prompts[0]
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_create_writes_file(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 10, 5), hold=True)
        stand = Stand(tmp_path, chat_ctx=tasks_ctx(), skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="утренняя сводка")
        fake.gate.set()
        await until(lambda: stand.agent.skill_job is None)
        path = skills_dir(tmp_path) / "agent" / "alpha" / "SKILL.md"
        assert path.read_text(encoding="utf-8") == ALPHA
        assert path.stat().st_mode & 0o777 == 0o600
        written = skill_rows(stand.events)[-1]
        assert written["kind"] == "skill_written"
        assert written["op"] == "create"
        assert written["name"] == "alpha"
        assert isinstance(written["ms"], int)
        assert any(key.startswith(SKILL_KEY) for key in stand.agent.queued)
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_update_keeps_name_and_body_in_prompt(tmp_path: Path) -> None:
    async def main() -> None:
        current = skill_text("alpha", "Альфа.", "Старый шаг.")
        path = put_agent_skill(tmp_path, "alpha", current)
        fake = FakeSummarizer(Summary(skill_text("beta", "Бета.", "Новый шаг."), 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        stand.start(FakeSession())
        reply = await stand.agent.skill_write(
            ctx("c1"), "update", name="alpha", request="добавь курс"
        )
        assert json.loads(reply.output)["event"] == "started"
        await until(lambda: stand.agent.skill_job is None)
        assert current in fake.prompts[0]
        assert "сохрани имя alpha" in fake.prompts[0]
        assert path.read_text(encoding="utf-8") == skill_text(
            "alpha", "Бета.", "Новый шаг."
        )
        assert not (skills_dir(tmp_path) / "agent" / "beta").exists()
        await stand.agent.stop_delegation()

    asyncio.run(main())


@pytest.mark.parametrize(
    ("result", "reason", "detail"),
    [
        (Summary("Тело без шапки.", 1, 1), "invalid", "нет frontmatter"),
        (Summary(skill_text("morning-brief"), 1, 1), "taken", "morning-brief"),
        (Summary(skill_text("Morning"), 1, 1), "invalid", "неверное имя"),
        (
            Summary(skill_text("alpha", body="т" * 4001), 1, 1),
            "invalid",
            "тело длиннее 4000",
        ),
        (Failure("no_key", 0), "no_key", ""),
        (Failure("timeout", 5), "timeout", ""),
    ],
)
def test_failures_announced_without_file(
    tmp_path: Path, result: Summary | Failure, reason: str, detail: str
) -> None:
    async def main() -> None:
        fake = FakeSummarizer(result)
        stand = Stand(tmp_path, skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: stand.agent.skill_job is None)
        failed = skill_rows(stand.events)[-1]
        assert failed["kind"] == "skill_failed"
        assert failed["reason"] == reason
        assert isinstance(failed["ms"], int)
        [outcome] = stand.agent.skill_outcomes.values()
        assert outcome.ok is False
        assert outcome.text == failure_text(reason, detail)
        assert not (skills_dir(tmp_path) / "agent").exists()
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_update_changed_file(tmp_path: Path) -> None:
    async def main() -> None:
        path = put_agent_skill(tmp_path, "alpha", skill_text("alpha", body="Был."))
        fake = FakeSummarizer(
            Summary(skill_text("alpha", body="Модель."), 1, 1), hold=True
        )
        stand = Stand(tmp_path, skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(
            ctx("c1"), "update", name="alpha", request="поправь"
        )
        await until(lambda: len(fake.prompts) == 1)
        path.write_text(skill_text("alpha", body="Руками."), encoding="utf-8")
        fake.gate.set()
        await until(lambda: stand.agent.skill_job is None)
        failed = skill_rows(stand.events)[-1]
        assert (failed["kind"], failed["reason"]) == ("skill_failed", "changed")
        assert path.read_text(encoding="utf-8") == skill_text("alpha", body="Руками.")
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_second_create_busy(tmp_path: Path) -> None:
    async def main() -> None:
        put_agent_skill(tmp_path, "alpha", skill_text("alpha"))
        put_agent_skill(tmp_path, "beta", skill_text("beta"))
        fake = FakeSummarizer(Summary(skill_text("alpha"), 1, 1), hold=True)
        stand = Stand(tmp_path, skill_model=fake)
        stand.start(FakeSession())
        agent = stand.agent
        await agent.skill_write(ctx("c1"), "update", name="alpha", request="поправь")
        with refused(SKILL_BUSY):
            await agent.skill_write(ctx("c2"), "create", request="ещё")
        with refused(SKILL_BUSY):
            await agent.skill_write(ctx("c3"), "update", name="beta", request="ещё")
        with refused(SKILL_BUSY):
            await agent.skill_write(ctx("c4"), "remove", name="alpha")
        reply = await agent.skill_write(ctx("c5"), "remove", name="beta")
        assert json.loads(reply.output) == {"ok": True, "op": "remove", "name": "beta"}
        assert not (skills_dir(tmp_path) / "agent" / "beta").exists()
        await until(lambda: len(fake.prompts) == 1)
        await agent.stop_delegation()

    asyncio.run(main())


def test_without_delegation(tmp_path: Path) -> None:
    async def main() -> None:
        directory = tmp_path / "instructions"
        shutil.copytree(EXAMPLE, directory)
        put_agent_skill(tmp_path, "alpha", skill_text("alpha"))
        loader = InstructionLoader(directory)
        instructions = loader.load()
        events = tmp_path / "events.jsonl"
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        agent = VocaAgent(
            loader=loader,
            instructions=instructions,
            log=JsonlLog(events, session="t"),
            cards=CardState(instructions),
            ctx_high=13926,
            ctx_low=6553,
            skills=SkillsTool(directory / "skills", SkillLimits()),
            skill_model=fake,
        )
        with refused(SKILL_NEEDS_HERMES):
            await agent.skill_write(ctx("c1"), "create", request="сводка")
        with refused(SKILL_NEEDS_HERMES):
            await agent.skill_write(ctx("c2"), "update", name="alpha", request="x")
        assert fake.prompts == []
        reply = await agent.skill_write(ctx("c3"), "remove", name="alpha")
        assert json.loads(reply.output) == {"ok": True, "op": "remove", "name": "alpha"}
        assert reply.reply_required is True
        assert not (directory / "skills" / "agent" / "alpha").exists()
        assert [(row["kind"], row["name"]) for row in skill_rows(events)] == [
            ("skill_removed", "alpha")
        ]

    asyncio.run(main())


def test_remove_without_model(tmp_path: Path) -> None:
    async def main() -> None:
        put_agent_skill(tmp_path, "alpha", skill_text("alpha"))
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        await stand.agent.skill_write(ctx("c1"), "remove", name="alpha")
        assert fake.prompts == []
        assert not (skills_dir(tmp_path) / "agent" / "alpha").exists()
        await stand.agent.stop_delegation()

    asyncio.run(main())


@pytest.mark.parametrize("shadowed", [False, True])
def test_system_refused(tmp_path: Path, shadowed: bool) -> None:
    async def main() -> None:
        if shadowed:
            put_agent_skill(tmp_path, "morning-brief", skill_text("morning-brief"))
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        with refused(SKILL_SYSTEM):
            await stand.agent.skill_write(
                ctx("c1"), "update", name="morning-brief", request="поправь"
            )
        with refused(SKILL_SYSTEM):
            await stand.agent.skill_write(ctx("c2"), "remove", name="morning-brief")
        assert fake.prompts == []
        assert (skills_dir(tmp_path) / "morning-brief" / "SKILL.md").is_file()
        assert (
            skills_dir(tmp_path) / "agent" / "morning-brief" / "SKILL.md"
        ).is_file() is shadowed
        assert skill_rows(stand.events) == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_unknown_and_bad_name(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        agent = stand.agent
        with refused(SKILL_UNKNOWN):
            await agent.skill_write(ctx("c1"), "update", name="gamma", request="x")
        with refused(SKILL_UNKNOWN):
            await agent.skill_write(ctx("c2"), "remove", name="gamma")
        for name in ("../x", "agent", ""):
            with refused(SKILL_NAME_NEEDED):
                await agent.skill_write(ctx("c3"), "update", name=name, request="x")
            with refused(SKILL_NAME_NEEDED):
                await agent.skill_write(ctx("c4"), "remove", name=name)
        assert fake.prompts == []
        await agent.stop_delegation()

    asyncio.run(main())


def test_not_sent_when_interrupted(tmp_path: Path) -> None:
    async def main() -> None:
        put_agent_skill(tmp_path, "alpha", skill_text("alpha"))
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        session = FakeSession()
        stand.start(session)
        for op, name in (("create", None), ("remove", "alpha")):
            turn = FakeTurn()
            turn.interrupt()
            reply = await stand.agent.skill_write(
                ctx("c1", turn), op, name=name, request="сводка"
            )
            assert json.loads(reply.output) == {"op": op, "event": "not_sent"}
            assert reply.reply_required is False
        await settle()
        assert stand.agent.skill_job is None
        assert fake.prompts == []
        assert session.calls == []
        assert (skills_dir(tmp_path) / "agent" / "alpha" / "SKILL.md").is_file()
        assert skill_rows(stand.events) == []
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_close_cancels_job(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 1, 1), hold=True)
        stand = Stand(tmp_path, skill_model=fake)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: len(fake.prompts) == 1)
        await stand.agent.stop_delegation()
        failed = skill_rows(stand.events)[-1]
        assert (failed["kind"], failed["reason"]) == ("skill_failed", "cancelled")
        assert isinstance(failed["ms"], int)
        assert stand.agent.skill_job is None
        assert not (skills_dir(tmp_path) / "agent").exists()
        assert stand.agent.skill_outcomes == {}

    asyncio.run(main())


READY = "Скилл «alpha» готов: Альфа: утренняя сводка."


def skill_facts(agent: VocaAgent) -> list[tuple[str, str]]:
    return [
        (item.type, item.output if item.type == "function_call_output" else "")
        for item in agent.chat_ctx.items
        if item.type in ("function_call", "function_call_output")
        and item.name == "skill_write"
    ]


def test_announced_in_pause_with_device(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        session = FakeSession()
        stand.start(session)
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: stand.agent.skill_job is None)
        await settle()
        assert READY not in [text for text, _, _ in session.calls]
        stand.open()
        await until(lambda: READY in [text for text, _, _ in session.calls])
        assert (READY, True, False) in session.calls
        await until(lambda: stand.agent.skill_outcomes == {})
        [call, output] = skill_facts(stand.agent)
        assert call[0] == "function_call"
        assert output[0] == "function_call_output"
        assert json.loads(output[1]) == {
            "event": "written",
            "op": "create",
            "name": "alpha",
            "description": "Альфа: утренняя сводка.",
        }
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_failure_announced(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(skill_text("morning-brief"), 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        session = FakeSession()
        stand.start(session)
        stand.open()
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        said = "Скилл с таким именем уже есть."
        await until(lambda: said in [text for text, _, _ in session.calls])
        await until(lambda: stand.agent.skill_outcomes == {})
        [_, output] = skill_facts(stand.agent)
        assert json.loads(output[1])["reason"] == "taken"
        await stand.agent.stop_delegation()

    asyncio.run(main())


def test_interrupted_announcement_repeated_once_in_history(tmp_path: Path) -> None:
    async def main() -> None:
        fake = FakeSummarizer(Summary(ALPHA, 1, 1))
        stand = Stand(tmp_path, skill_model=fake)
        session = FakeSession(interrupts=[False, True])
        stand.start(session)
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: stand.agent.skill_job is None)
        stand.open()
        await until(lambda: [text for text, _, _ in session.calls].count(READY) == 2)
        await until(lambda: stand.agent.skill_outcomes == {})
        assert len(skill_facts(stand.agent)) == 2
        await stand.agent.stop_delegation()

    asyncio.run(main())


class BrokenSummarizer(FakeSummarizer):
    async def summarize(self, prompt: str) -> Summary | Failure:
        self.prompts.append(prompt)
        raise RuntimeError("сломался")


@pytest.mark.parametrize(
    ("model", "reason"),
    [
        (
            FakeSummarizer(Summary(skill_text("alpha", body="шаг \ud800"), 1, 1)),
            "write",
        ),
        (BrokenSummarizer(Summary(ALPHA, 1, 1)), "error"),
    ],
)
def test_writer_exception_announced(
    tmp_path: Path, model: FakeSummarizer, reason: str
) -> None:
    async def main() -> None:
        stand = Stand(tmp_path, skill_model=model)
        stand.start(FakeSession())
        await stand.agent.skill_write(ctx("c1"), "create", request="сводка")
        await until(lambda: bool(stand.agent.skill_outcomes))
        assert stand.agent.skill_job is None
        failed = skill_rows(stand.events)[-1]
        assert (failed["kind"], failed["reason"]) == ("skill_failed", reason)
        [outcome] = stand.agent.skill_outcomes.values()
        assert outcome.text == failure_text(reason)
        assert any(key.startswith(SKILL_KEY) for key in stand.agent.queued)
        reply = await stand.agent.skill_write(ctx("c2"), "create", request="ещё")
        assert json.loads(reply.output)["event"] == "started"
        await stand.agent.stop_delegation()

    asyncio.run(main())
