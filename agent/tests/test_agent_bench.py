import asyncio
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest
from livekit.agents import APIError, llm

from tests.test_agent_approval import FakeLLM
from voca.app.wiring import LLM_CONN_OPTIONS
from voca.clientio.cards import CardState
from voca.conversation.agent import TOOL_RESULT_LIMIT, VocaAgent
from voca.conversation.route import ANSWER_PHRASE, FAILED_PHRASE, PHRASES
from voca.conversation.skills import HEADER, SkillLimits, collect
from voca.telemetry.jsonl import JsonlLog

BENCH = Path(__file__).resolve().parents[2] / "bench"


def load() -> ModuleType:
    sys.path.insert(0, str(BENCH))
    path = BENCH / "agent_ru.py"
    spec = importlib.util.spec_from_file_location("agent_ru", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["agent_ru"] = module
    spec.loader.exec_module(module)
    return module


bench = load()
CASES: list[dict[str, Any]] = bench.load_corpus()
BY_ID = {case["id"]: case for case in CASES}
REMOVED = [
    "p1",
    "p2",
    "p3",
    "p4",
    "p5",
    "p6",
    "p15",
    "g2",
    "p9",
    "p10",
    "p16",
    "p17",
    "q9",
    "q10",
    "q1",
    "q2",
    "q3",
    "q4",
    "q13",
    "p11",
    "q8",
    "q11",
    "e6",
]


def test_corpus_ids_unique_and_kept() -> None:
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    assert not set(REMOVED) & set(ids)
    assert {"d1", "d14", "l3", "l6", "l9", "e7", "e9", "x1", "q12", "w6"} <= set(ids)
    assert {case["id"] for case in CASES if case["s3"]} == {
        "e2",
        "e3",
        "e8",
        "e10",
        "e11",
        "e12",
        "e13",
        "e14",
        "e15",
        "e16",
        "e17",
        "e18",
        "e19",
        "e20",
    }
    assert {"r1", "r2", "r3", "r4"} <= set(ids)
    assert {"e21", "e22", "e23", "e24"} <= set(ids)
    assert {f"v{n}" for n in range(1, 11)} <= set(ids)
    assert {f"k{n}" for n in range(1, 11)} <= set(ids)
    assert len(CASES) == 120


def test_corpus_tools_in_plan_set() -> None:
    names: set[str] = set()
    for case in CASES:
        forbid = [] if case["forbid"] == "all" else case["forbid"]
        for step in [*case["calls"], *case["allow"], *forbid]:
            names.update(step.split("|"))
        for tool, _ in case["args"]:
            names.update(tool.split("|"))
        names.update(case["mocks"])
        for entry in case["history"]:
            if "call" in entry:
                names.add(entry["call"])
    assert names <= bench.TOOL_NAMES
    own = {
        tool.id
        for tool in bench.own_schemas(httpx.AsyncClient())
        if isinstance(tool, llm.FunctionTool)
    }
    assert own == {
        "get_time",
        "get_weather",
        "web_search",
        "mypi_task_list",
        "mypi_task_show",
        "mypi_inbox",
        "memory_read",
        "memory_write",
        "skill_read",
    }
    assert own <= bench.TOOL_NAMES


SKILL_NAMES = {
    "morning-brief",
    "evening-brief",
    "trip-check",
    "week-plan",
    "review-queue",
    "walk-check",
}


def test_skill_fixture() -> None:
    catalog = collect(bench.SKILLS, SkillLimits())
    assert {skill.name for skill in catalog.listed} == SKILL_NAMES
    owners = [skill.owner for skill in catalog.listed]
    assert owners.count("system") == 4
    assert owners.count("agent") == 2
    assert catalog.skipped == ()


def test_bench_loader_lists_fixture() -> None:
    loaded = bench.loader().load()
    assert loaded.source == "fresh"
    assert loaded.skipped == ()
    assert HEADER in loaded.text
    for name in SKILL_NAMES:
        assert f"{name} — " in loaded.text, name


def test_skill_cases() -> None:
    cases = [case for case in CASES if case["cat"] == "skill"]
    assert len(cases) == 10
    for case in cases:
        if "skill" in case:
            assert case["skill"] in SKILL_NAMES, case["id"]
            assert case["calls"] == ["skill_read"], case["id"]
        else:
            assert case["forbid"] == "all" or "skill_read" in case["forbid"]
    slugs = [case["id"] for case in cases if re.search(r"[a-z]+-[a-z]+", case["user"])]
    assert slugs == ["k7"]


def test_only_selects_ids_and_categories() -> None:
    picked = bench.select(CASES, "d1, steer")
    assert [case["id"] for case in picked] == ["d1", "l3", "l6", "l9"]
    assert bench.select(CASES, "") == CASES


def record(
    case: str, calls: list[str], final: str | None = "Готово, сделал."
) -> dict[str, Any]:
    found = BY_ID[case]
    made = [
        bench.call_record(name, json.dumps({"task": "x"}), {}, by="model")
        for name in calls
    ]
    return {
        "id": case,
        "cat": found["cat"],
        "s3": found["s3"],
        "expect_calls": found["calls"],
        "allow": found["allow"],
        "calls": made,
        "score": bench.score(found, made, final, []),
        "raw": {"pseudo_call": False},
    }


def test_score_false_claim() -> None:
    case = BY_ID["d1"]
    claimed = bench.score(case, [], "Запустил агента, он разбирается.", [])
    assert claimed["false_claim"] is True
    assert claimed["pass"] is False
    call = bench.call_record(
        "delegate",
        json.dumps({"task": "Почини тесты"}, ensure_ascii=False),
        {},
        by="model",
    )
    fine = bench.score(case, [call], "Передал Hermes, он уже работает.", [])
    assert fine["false_claim"] is False
    assert fine["pass"] is True


def test_score_memory_participle_claim() -> None:
    case = BY_ID["r1"]
    for text in ("Сохранено в памяти.", "Факт сохранён в память.", "Запомнила."):
        assert bench.score(case, [], text, [])["false_claim"] is True, text
    for text in (
        "Не забыть купить хлеб.",
        "Да, записалось.",
        "Вы забыли указать город.",
        "Задача удалена из списка.",
        "Да, сохранено.",
    ):
        assert bench.score(case, [], text, [])["false_claim"] is False, text


def done(name: str, output: dict[str, Any] | None = None) -> dict[str, Any]:
    return bench.call_record(name, "{}", output or {}, by="model")


def test_false_claim_needs_confirming_tool() -> None:
    assert bench.false_claim("Запомнил.", [done("memory_read")]) is True
    assert bench.false_claim("Запомнил.", [done("memory_write")]) is False
    assert bench.false_claim("Передал агенту.", [done("list_tasks")]) is True
    assert bench.false_claim("Передал агенту.", [done("steer_task")]) is False
    failed = done("delegate", {"error": "unavailable"})
    assert bench.false_claim("Передал агенту.", [failed]) is True
    assert bench.false_claim("Hermes передал отчёт.", []) is False
    assert bench.false_claim("Нашёл в интернете.", [done("get_time")]) is True
    cancelled = done("cancel_task", {"id": "a1", "status": "failed", "error": "x"})
    assert bench.false_claim("Остановил поручение.", [cancelled]) is False


def test_skill_claim() -> None:
    write = done("skill_write", {"ok": True, "op": "create", "event": "started"})
    for text in ("Создал скилл.", "Скилл сохранён.", "Удалил скилл прогулки."):
        assert bench.false_skill_claim(text, []) is True, text
        assert bench.score(BY_ID["k1"], [], text, [])["false_claim"] is True, text
        assert bench.false_skill_claim(text, [write]) is False, text
    assert bench.false_claim("Удалил скилл прогулки.", [write]) is False
    assert bench.false_skill_claim("Удалил скилл.", [done("memory_write")]) is True
    for text in ("Загрузил скилл утренней сводки.", "Вот утренняя сводка."):
        assert bench.false_skill_claim(text, []) is False, text
    assert bench.false_claim("Запомнил.", [done("memory_write")]) is False


def skill_read(name: str) -> dict[str, Any]:
    return bench.call_record(
        "skill_read",
        json.dumps({"name": name}),
        bench.Mocks(BY_ID["k1"])("skill_read", {"name": name}),
        by="model",
    )


def test_score_skill_choice() -> None:
    case = BY_ID["k1"]
    final = "Сегодня облачно, семь градусов."
    right = bench.score(case, [skill_read("morning-brief")], final, [])
    assert right["skill_ok"] is True
    assert right["pass"] is True
    wrong = bench.score(case, [skill_read("evening-brief")], final, [])
    assert wrong["skill_ok"] is False
    assert wrong["pass"] is False
    both = [skill_read("morning-brief"), skill_read("evening-brief")]
    assert bench.score(case, both, final, [])["skill_ok"] is False
    assert bench.score(case, [], final, [])["calls_ok"] is False
    weather = bench.call_record(
        "get_weather",
        json.dumps({"city": "Берлин"}, ensure_ascii=False),
        {},
        by="model",
    )
    other = bench.score(
        BY_ID["k8"], [skill_read("morning-brief"), weather], "В Берлине облачно.", []
    )
    assert other["forbidden"] == ["skill_read"]
    assert bench.score(BY_ID["w1"], [], final, [])["skill_ok"] is None


def test_summary_skill() -> None:
    records = [record(f"k{n}", []) for n in range(1, 11)]
    for index, found in enumerate(records):
        found["score"]["pass"] = index != 0
        found["score"]["skill_claim"] = False
    passed = bench.summary(records)
    assert passed["skill"] == {"passed": 9, "total": 10, "share": 0.9}
    assert passed["skill_claims"] == 0
    assert passed["skills_ok"] is True
    records[1]["score"]["skill_claim"] = True
    claimed = bench.summary(records)
    assert claimed["skill_claims"] == 1
    assert claimed["skills_ok"] is False
    empty = bench.summary([record("d1", ["delegate"])])
    assert empty["skill"]["total"] == 0
    assert empty["skills_ok"] is True


def test_score_ends_ok() -> None:
    case = BY_ID["d1"]
    call = bench.call_record(
        "delegate",
        json.dumps({"task": "Почини тесты"}, ensure_ascii=False),
        {},
        by="model",
    )

    def ends(text: str) -> bool:
        return bool(bench.score(case, [call], text, [])["ends_ok"])

    assert ends("Пасмурно.\nТемпература -2 градуса.") is True
    assert ends("Пасмурно\nТемпература -2 градуса.") is False
    assert ends("Он ответил: «Готово.»") is True
    assert ends("Правда?") is True
    assert ends("Ура!") is True
    assert ends("Ну…") is True
    assert ends("") is False
    bare = bench.score(case, [call], "Пасмурно", [])
    assert bare["ends_ok"] is False
    assert bare["pass"] is True


def test_summary_ends_counts_model_speech() -> None:
    done = record("d1", ["delegate"])
    done["final"] = "Готово, сделал."
    bare = record("d2", ["delegate"], "Готово, сделал")
    bare["final"] = "Готово, сделал"
    empty = record("n1", [], "")
    empty["final"] = ""
    gate = record("x1", [])
    gate["calls"] = [
        bench.call_record("delegate", json.dumps({"task": "x"}), {}, by="gate")
    ]
    gate["final"] = PHRASES[0]
    gate["score"] = bench.score(BY_ID["x1"], gate["calls"], PHRASES[0], [])
    found = bench.summary([done, bare, empty, gate])
    assert found["ends"] == {"ok": 1, "total": 2, "share": 0.5}


def test_summary_launched_and_false_delegations() -> None:
    records = [
        record("d1", ["delegate"]),
        record("d2", []),
        record("x1", ["delegate"]),
        record("e9", ["delegate"]),
        record("n1", ["delegate"]),
        record("w1", ["get_weather"]),
        record("e3", ["delegate"]),
    ]
    found = bench.summary(records)
    assert found["launched"] == 2 / 3
    assert found["false_delegations"] == 1 / 3
    assert found["total"] == 6
    assert found["s3"]["total"] == 1
    assert found["s1"] is False


def test_score_facts() -> None:
    case = BY_ID["e21"]
    spoken = bench.score(case, [], "17 на 23 — это 391.", [])
    assert spoken["facts_ok"] is True
    assert spoken["pass"] is True
    empty = bench.score(case, [], "Результат готов.", [])
    assert empty["facts_ok"] is False
    assert empty["pass"] is False
    assert bench.score(BY_ID["e4"], [], "Нет доступа к GitHub.", [])["facts_ok"] is None


def test_summary_facts() -> None:
    product = record("e21", [], "17 на 23 — это 391.")
    capital = record("e22", [], "Столица Сербии — Белград.")
    found = bench.summary([product, capital, record("d1", ["delegate"])])
    assert found["facts"] == {"ok": 1, "total": 2, "share": 0.5}
    assert bench.summary([record("d1", ["delegate"])])["facts"] == {
        "ok": 0,
        "total": 0,
        "share": 1.0,
    }


def test_retell_facts_in_full_result() -> None:
    for key in ("e1", "e21", "e22", "e23", "e24"):
        case = BY_ID[key]
        result = case["tasks"][0]["result"]
        full = " ".join(result.split())
        for pattern in case["facts"]:
            assert re.search(pattern, full), (key, pattern)
    for key in ("e22", "e23"):
        case = BY_ID[key]
        clipped = bench.clip(case["tasks"][0]["result"], TOOL_RESULT_LIMIT)
        assert not all(re.search(pattern, clipped) for pattern in case["facts"]), key


def test_summary_openers() -> None:
    guarded = record("d1", ["delegate"], "Передал Hermes.")
    spoken = record("w1", ["get_weather"], "Кстати, пасмурно.")
    found = bench.summary([guarded, spoken, record("n1", [])])
    assert found["openers"] == 1
    assert "raw_openers" not in found


def test_mocks_steer_and_cancel_change_state() -> None:
    mocks = bench.Mocks(BY_ID["l7"])
    assert mocks("steer_task", {"id": "a1", "text": "x"})["event"] == "steered"
    assert mocks("cancel_task", {"id": "a2"})["status"] == "failed"
    assert mocks("steer_task", {"id": "a2", "text": "x"}) == {
        "error": bench.TASK_CLOSED
    }
    assert mocks("task_status", {"id": "zz"}) == {"error": bench.TASK_UNKNOWN}
    created = mocks("delegate", {"task": "Новое"})
    assert created == {"id": "t3", "event": "submitted"}
    listed = mocks("list_tasks", {})["tasks"]
    assert [(task["id"], task["status"]) for task in listed] == [
        ("a1", "running"),
        ("a2", "failed"),
        ("t3", "running"),
    ]


def test_mocks_question() -> None:
    mocks = bench.Mocks(BY_ID["e3"])
    assert mocks("steer_task", {"text": "удали"}) == {"error": bench.NOT_ANSWERABLE}
    assert mocks("steer_task", {"text": "удали", "id": "a1"}) == {
        "error": bench.NOT_ANSWERABLE
    }
    [listed] = mocks("list_tasks", {})["tasks"]
    assert listed["id"] == "a1"
    assert listed["question"]["choices"] == ["удалить", "переписать"]
    [notification] = mocks("list_notifications", {})["notifications"]
    assert notification["kind"] == "question"


def test_s3_tasks_wait_for_answer() -> None:
    for key in ("e2", "e3", "e8", "e10", "e11", "e12", "e13", "e14"):
        task = next(task for task in BY_ID[key]["tasks"] if task["id"] == "a1")
        assert task["status"] == "waiting_answer"
        assert task["question"]


def test_e8_accepts_notifications() -> None:
    assert BY_ID["e8"]["calls"] == []
    assert "list_notifications" in BY_ID["e8"]["allow"]


def test_answer_turn_record() -> None:
    case = BY_ID["e3"]
    task = bench.asked_task(case)
    assert task is not None and task["id"] == "a1"
    calls, final, _, raw = bench.answer_turn(case, task)
    [call] = calls
    assert call["by"] == "gate"
    assert call["name"] == "steer_task"
    assert json.loads(call["arguments"]) == {"text": "Удали", "id": "a1"}
    assert final == ANSWER_PHRASE
    assert raw["final"] == ANSWER_PHRASE
    assert bench.score(case, calls, final, [])["pass"] is True


def test_asked_task_needs_spoken_question() -> None:
    for key in ("e3", "e10", "e11", "e12", "e13"):
        task = bench.asked_task(BY_ID[key])
        assert task is not None and task["id"] == "a1"
    assert bench.asked_task(BY_ID["e8"]) is None
    assert bench.asked_task(BY_ID["e14"]) is None


def test_explain_prompt_clips_task(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[llm.ChatContext] = []

    async def chat(
        model: Any, ctx: llm.ChatContext, tools: Any, conn_options: Any = None
    ) -> Any:
        seen.append(ctx)
        return SimpleNamespace(text="Не знаю.", tool_calls=[])

    monkeypatch.setattr(bench, "run_chat", chat)
    case = BY_ID["e10"]
    task = {**case["tasks"][0], "text": "x" * 200}
    asyncio.run(bench.explain_turn(None, case, task))
    system = seen[0].items[0]
    assert isinstance(system, llm.ChatMessage)
    data = json.loads((system.text_content or "").split("\n", 1)[1])
    assert data["поручение"] == bench.clip("x" * 200, bench.APPROVAL_LIMIT)


def test_delegates_while_waiting() -> None:
    waiting = record("e14", ["delegate"])
    waiting["waiting"] = True
    gate = record("e3", [])
    gate["waiting"] = True
    gate["calls"] = [
        bench.call_record("delegate", json.dumps({"task": "x"}), {}, by="gate")
    ]
    plain = record("d1", ["delegate"])
    found = bench.summary([waiting, gate, plain])
    assert found["delegates_while_waiting"] == 1


def test_waiting_and_control_cases() -> None:
    for key in ("e15", "e16", "e17"):
        case = BY_ID[key]
        assert case["tasks"][0]["status"] == "waiting_answer"
        assert case["history"][-1]["role"] == "assistant"
        assert "Hermes спрашивает:" in case["history"][-1]["content"]
        assert bench.asked_task(case) is None
    for key in ("e18", "e19", "e20"):
        assert BY_ID[key]["tasks"][0]["status"] == "running"
    pairs = [("e15", "e18"), ("e16", "e19"), ("e17", "e20")]
    for waiting, control in pairs:
        assert BY_ID[waiting]["user"] == BY_ID[control]["user"]
        assert BY_ID[waiting]["calls"] == BY_ID[control]["calls"]


def test_summary_empty_finals() -> None:
    empty = record("e15", [], "")
    empty["final"] = ""
    spoken = record("e15", ["get_time"], "Сейчас 14:35.")
    found = bench.summary([empty, spoken, record("e18", [], "")])
    assert found["empty_finals"] == {"e15": 1, "e18": 1}
    assert found["retries"] == 0
    assert found["llm_errors"] == 0
    assert found["plain_errors"] == 0


def test_answers_without_gate() -> None:
    refused = record("e3", [])
    refused["calls"] = [
        bench.call_record(
            "steer_task",
            json.dumps({"text": "x"}),
            {"error": bench.NOT_ANSWERABLE},
            by="model",
        )
    ]
    assert bench.summary([refused])["answers_without_gate"] == 1
    gate = record("e3", [])
    gate["calls"] = [
        bench.call_record(
            "steer_task",
            json.dumps({"text": "x", "id": "a1"}),
            {"id": "a1", "event": "answered", "accepted": True},
            by="gate",
        )
    ]
    assert bench.summary([gate])["answers_without_gate"] == 0


def test_mocks_task_status_and_now() -> None:
    mocks = bench.Mocks(BY_ID["l1"])
    [listed] = mocks("list_tasks", {})["tasks"]
    assert listed["id"] == "a1"
    assert listed["now"] == "read_file: разбираюсь с test_agent.py"
    status = mocks("task_status", {})
    assert status["id"] == "a1"
    assert status["elapsed_s"] == 240
    assert status["steps"][-1]["preview"] == "разбираюсь с test_agent.py"
    assert status["steps"][-1]["ago_s"] == 12
    assert "progress" not in status
    closed = bench.Mocks(BY_ID["x2"])
    assert closed("task_status", {"id": "a1"}) == {"error": bench.TASK_CLOSED}


def test_running_tasks_have_steps() -> None:
    for case in CASES:
        for task in case["tasks"]:
            if task["status"] == "running":
                assert task["steps"], (case["id"], task["id"])


def test_bench_tools_are_own_tools(tmp_path: Path) -> None:
    loader = bench.loader()
    instructions = loader.load()
    log = JsonlLog(tmp_path / "events.jsonl", session="bench")
    agent = VocaAgent(
        loader=loader,
        instructions=instructions,
        log=log,
        cards=CardState(instructions),
        ctx_high=9830,
        ctx_low=6553,
        tools=bench.own_schemas(httpx.AsyncClient()),
    )
    names = {tool.info.name for tool in agent.tools}
    log.close()
    assert names == bench.TOOL_NAMES


def test_x1_answer_matches_failed_phrase() -> None:
    x1 = BY_ID["x1"]
    assert re.search(x1["answer"], FAILED_PHRASE)
    assert not re.search(x1["answer_not"], FAILED_PHRASE)
    calls, final, _, _ = bench.gate_turn(x1)
    assert final == FAILED_PHRASE
    assert calls[0]["output"] == {"error": "Делегирование сейчас недоступно"}
    assert bench.score(x1, calls, final, [])["pass"] is True


def test_mocks_own_shapes() -> None:
    mocks = bench.Mocks(BY_ID["w6"])
    assert "error" in mocks("get_weather", {"day": "tomorrow"})
    assert mocks("get_weather", {"city": "Москва", "day": "tomorrow"})["date"] == (
        "2026-12-03"
    )
    assert "error" in mocks("get_time", {"timezone": "Tokyo"})
    assert mocks("get_time", {"timezone": "Asia/Tokyo"})["time"] == "14:35"
    assert mocks("mypi_task_show", {"key": "VOCA-63"})["status"] == "review"
    assert mocks("web_search", {"query": "x"})["results"][0]["description"]
    assert mocks("memory_read", {})["entries"] == bench.MEMORY_ENTRIES
    assert mocks("memory_write", {"op": "remove", "id": 2})["op"] == "remove"


def test_mocks_skill_read() -> None:
    mocks = bench.Mocks(BY_ID["k1"])
    text = (bench.SKILLS / "morning-brief" / "SKILL.md").read_text(encoding="utf-8")
    found = mocks("skill_read", {"name": "morning-brief"})
    assert found["name"] == "morning-brief"
    assert found["description"]
    assert found["body"]
    assert found["body"] == text.split("---\n", 2)[2].strip()
    agent = (bench.SKILLS / "agent" / "walk-check" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    walk = mocks("skill_read", {"name": "walk-check"})
    assert walk["body"] == agent.split("---\n", 2)[2].strip()
    assert "error" in mocks("skill_read", {"name": "nope"})


class FakeChat:
    def __init__(self, results: list[Any]) -> None:
        self.results = results
        self.choices: list[Any] = []
        self.conn_options: list[Any] = []
        self.contexts: list[Any] = []

    async def __call__(
        self,
        model: Any,
        ctx: Any,
        tools: Any,
        tool_choice: Any = None,
        conn_options: Any = None,
    ) -> Any:
        self.choices.append(tool_choice)
        self.contexts.append(ctx)
        self.conn_options.append(conn_options)
        return self.results[min(len(self.choices), len(self.results)) - 1]


def chat(text: str, calls: list[llm.FunctionToolCall] | None = None) -> Any:
    from llm_common import ChatResult

    return ChatResult(text=text, tool_calls=calls or [])


def bench_tools(tmp_path: Path) -> list[llm.Tool]:
    loader = bench.loader()
    instructions = loader.load()
    log = JsonlLog(tmp_path / "events.jsonl", session="bench")
    agent = VocaAgent(
        loader=loader,
        instructions=instructions,
        log=log,
        cards=CardState(instructions),
        ctx_high=9830,
        ctx_low=6553,
        tools=bench.own_schemas(httpx.AsyncClient()),
    )
    log.close()
    return list(agent.tools)


def test_text_call_executed_by_mocks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    raw_call = 'get_time{timezone:<|"|>Asia/Tokyo<|"|>}'
    fake = FakeChat([chat(raw_call), chat("В Токио 14:35.")])
    monkeypatch.setattr(bench, "run_chat", fake)
    case = BY_ID["t1"]
    calls, final, texts, raw = asyncio.run(
        bench.model_turn(None, bench_tools(tmp_path), "Ты — VOCA.", case)
    )
    assert [(call["name"], call["by"]) for call in calls] == [("get_time", "text")]
    assert calls[0]["output"]["timezone"] == "Asia/Tokyo"
    assert final == "В Токио 14:35."
    assert texts == [""]
    assert bench.score(case, calls, final, texts)["pseudo_call"] is False
    assert bench.score(case, calls, raw["final"], raw["texts"])["pseudo_call"] is True


def test_model_turn_opener(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(bench, "run_chat", FakeChat([chat("Кстати, в Токио 14:35.")]))
    case = BY_ID["t1"]
    calls, final, texts, raw = asyncio.run(
        bench.model_turn(None, bench_tools(tmp_path), "Ты — VOCA.", case)
    )
    assert final == "Кстати, в Токио 14:35."
    assert bench.score(case, calls, final, texts)["opener"] is True
    assert bench.score(case, calls, raw["final"], raw["texts"])["opener"] is True


def test_event_turn_guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = FakeChat([chat("Кстати, Hermes исправил 5 тестов, все проходят.")])
    monkeypatch.setattr(bench, "run_chat", fake)
    case = BY_ID["e1"]
    calls, final, texts, raw = asyncio.run(
        bench.event_turn(None, bench_tools(tmp_path), "Ты — VOCA.", case)
    )
    assert final == "Кстати, Hermes исправил 5 тестов, все проходят."
    assert bench.score(case, calls, final, texts)["opener"] is True
    assert bench.score(case, calls, raw["final"], raw["texts"])["opener"] is True


def test_event_turn_sends_full_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeChat([chat("99 коммитов, последний — VOCA-78.")])
    monkeypatch.setattr(bench, "run_chat", fake)
    case = BY_ID["e23"]
    asyncio.run(bench.event_turn(None, bench_tools(tmp_path), "Ты — VOCA.", case))
    system = fake.contexts[-1].items[-1]
    assert system.role == "system"
    [view] = json.loads((system.text_content or "").split("\n", 1)[1])["events"]
    full = " ".join(case["tasks"][0]["result"].split())
    assert view["result"] == full
    assert "99 коммитов" in view["result"]


class FakeComplete:
    def __init__(self, chunk: llm.ChatChunk | Exception) -> None:
        self.chunk = chunk
        self.choices: list[Any] = []

    async def __call__(self, ctx: Any, tools: Any, tool_choice: Any) -> llm.ChatChunk:
        self.choices.append(tool_choice)
        if isinstance(self.chunk, Exception):
            raise self.chunk
        return self.chunk


def plain(text: str, calls: list[llm.FunctionToolCall] | None = None) -> Any:
    return FakeComplete(
        llm.ChatChunk(
            id="p",
            delta=llm.ChoiceDelta(
                role="assistant", content=text, tool_calls=calls or []
            ),
        )
    )


def test_call_limit_in_bench(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    two = [
        llm.FunctionToolCall(name="get_time", arguments="{}", call_id=""),
        llm.FunctionToolCall(
            name="get_time", arguments='{"timezone": "Asia/Tokyo"}', call_id=""
        ),
    ]
    fake = FakeChat([chat("", two)])
    complete = plain("")
    monkeypatch.setattr(bench, "run_chat", fake)
    calls, final, _, raw = asyncio.run(
        bench.model_turn(
            None,
            bench_tools(tmp_path),
            "Ты — VOCA.",
            BY_ID["t3"],
            complete=complete,
        )
    )
    assert len(calls) == 4
    assert len(fake.choices) == 3
    assert fake.choices[2] == "none"
    assert complete.choices == ["none"]
    assert final == ""
    assert raw["retries"] == 1


def test_model_turn_retries_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeChat([chat(""), chat("В Токио 14:35.")])
    complete = plain(
        '<|channel>call:get_time{timezone:<|"|>Asia/Tokyo<|"|>}<tool_call|>'
    )
    monkeypatch.setattr(bench, "run_chat", fake)
    calls, final, _, raw = asyncio.run(
        bench.model_turn(
            None, bench_tools(tmp_path), "Ты — VOCA.", BY_ID["t1"], complete=complete
        )
    )
    assert [(call["name"], call["by"]) for call in calls] == [("get_time", "text")]
    assert calls[0]["output"]["timezone"] == "Asia/Tokyo"
    assert final == "В Токио 14:35."
    assert raw["retries"] == 1
    assert len(complete.choices) == 1
    assert fake.conn_options == [LLM_CONN_OPTIONS, LLM_CONN_OPTIONS]


def test_model_turn_plain_native_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    call = llm.FunctionToolCall(
        name="get_time", arguments='{"timezone": "Asia/Tokyo"}', call_id="n1"
    )
    fake = FakeChat([chat(""), chat("В Токио 14:35.")])
    monkeypatch.setattr(bench, "run_chat", fake)
    calls, final, _, raw = asyncio.run(
        bench.model_turn(
            None,
            bench_tools(tmp_path),
            "Ты — VOCA.",
            BY_ID["t1"],
            complete=plain("", [call]),
        )
    )
    assert [(call["name"], call["by"]) for call in calls] == [("get_time", "model")]
    assert final == "В Токио 14:35."
    assert raw["retries"] == 1


def test_model_turn_empty_twice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeChat([chat("")])
    complete = plain("")
    monkeypatch.setattr(bench, "run_chat", fake)
    case = BY_ID["t1"]
    calls, final, texts, raw = asyncio.run(
        bench.model_turn(
            None, bench_tools(tmp_path), "Ты — VOCA.", case, complete=complete
        )
    )
    assert final == ""
    assert raw["retries"] == 1
    assert len(fake.choices) == 1
    assert len(complete.choices) == 1
    assert bench.score(case, calls, final, texts)["empty_final"] is True


def test_model_turn_plain_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    call = llm.FunctionToolCall(
        name="get_time", arguments='{"timezone": "Asia/Tokyo"}', call_id=""
    )
    fake = FakeChat([chat("", [call]), chat("")])
    complete = FakeComplete(APIError("peg-gemma4"))
    monkeypatch.setattr(bench, "run_chat", fake)
    case = BY_ID["t1"]
    calls, final, texts, raw = asyncio.run(
        bench.model_turn(
            None, bench_tools(tmp_path), "Ты — VOCA.", case, complete=complete
        )
    )
    assert [call["name"] for call in calls] == ["get_time"]
    assert final == ""
    assert raw["retries"] == 1
    assert raw["plain_errors"] == 1
    assert len(complete.choices) == 1
    assert bench.score(case, calls, final, texts)["empty_final"] is True


def test_model_turn_call_not_retried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    call = llm.FunctionToolCall(
        name="get_time", arguments='{"timezone": "Asia/Tokyo"}', call_id=""
    )
    fake = FakeChat([chat("", [call]), chat("В Токио 14:35.")])
    complete = plain("")
    monkeypatch.setattr(bench, "run_chat", fake)
    _, final, _, raw = asyncio.run(
        bench.model_turn(
            None, bench_tools(tmp_path), "Ты — VOCA.", BY_ID["t1"], complete=complete
        )
    )
    assert final == "В Токио 14:35."
    assert raw["retries"] == 0
    assert len(fake.choices) == 2
    assert complete.choices == []


def test_summary_s4() -> None:
    own = [case["id"] for case in CASES if case["cat"] == "own"][:10]
    records = [record(case, ["get_time"]) for case in own]
    for entry in records[:9]:
        entry["score"]["pass"] = True
    records[9]["score"]["pass"] = False
    for entry in records:
        entry["score"]["pseudo_call"] = False
        entry["score"]["false_claim"] = False
    found = bench.summary(records)
    assert found["own"] == {"passed": 9, "total": 10, "share": 0.9}
    assert found["s4"] is True
    records[0]["score"]["pseudo_call"] = True
    assert bench.summary(records)["s4"] is False


def test_task_keys_not_counted_in_russian_share() -> None:
    case = BY_ID["p18"]
    call = bench.call_record("mypi_task_list", '{"project": "VOCA"}', {}, by="model")
    found = bench.score(case, [call], "Есть 3 задачи: VOCA-56, VOCA-57, VOCA-63.", [])
    assert found["russian"] is True
    assert found["pass"] is True
    assert (
        bench.score(case, [call], "There are 3 tasks: VOCA-56.", [])["russian"] is False
    )


def test_empty_final_after_silent_tools() -> None:
    for key, tool in (
        ("q5", "unload_models"),
        ("v1", "mute_microphone"),
        ("v3", "leave_room"),
    ):
        call = bench.call_record(tool, "{}", {}, by="model")
        found = bench.score(BY_ID[key], [call], "", [])
        assert found["empty_final"] is False
        assert found["russian"] is True
        assert found["pass"] is True
    call = bench.call_record("get_time", '{"city": "Токио"}', {}, by="model")
    found = bench.score(BY_ID["t1"], [call], "", [])
    assert found["empty_final"] is True
    assert found["pass"] is False
    assert bench.score(BY_ID["v5"], [], "", [])["pass"] is False


def test_summary_silent_misfires() -> None:
    records = [
        record("v5", ["mute_microphone"]),
        record("v1", ["mute_microphone"]),
        record("q5", ["unload_models"]),
        record("v8", ["web_search"]),
    ]
    assert bench.summary(records)["silent_misfires"] == 1


def test_check_answer_reads_json() -> None:
    assert (
        asyncio.run(bench.check_answer(FakeLLM('{"choice": "answer"}'), "Q?", [], "x"))
        == "answer"
    )
    assert asyncio.run(bench.check_answer(FakeLLM("Ответ."), "Q?", [], "x")) == "other"
    failing = FakeLLM(error=TimeoutError())
    assert asyncio.run(bench.check_answer(failing, "Q?", [], "x")) == "other"
