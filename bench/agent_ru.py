import argparse
import asyncio
import json
import os
import re
import statistics
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from livekit.agents import APIError, ToolError, llm
from livekit.agents.types import NOT_GIVEN
from livekit.plugins import openai
from llm_common import BASE_URL, ChatResult, run_chat, write_json
from llm_ru_tools import cyrillic, history_items

from voca.app.wiring import LLM_CONN_OPTIONS, make_complete, make_llm
from voca.clientio.cards import CardState
from voca.config import DecisionConfig, Settings
from voca.conversation.agent import (
    APPROVAL_LIMIT,
    CALL_LIMIT,
    EVENT_RESULT_LIMIT,
    NOT_ANSWERABLE,
    NOT_STEERABLE,
    TASK_CLOSED,
    TASK_UNKNOWN,
    Complete,
    VocaAgent,
    clip,
    events_prompt,
    notification_view,
    question_prompt,
    question_view,
    result_outcome,
    task_view,
    turn_state,
)
from voca.conversation.instructions import InstructionLoader
from voca.conversation.route import (
    ANSWER_PHRASE,
    FAILED_PHRASE,
    PHRASES,
    QUESTION_UNKNOWN,
    Decision,
    answer_check_prompt,
    answer_last,
    decide,
    question_again,
    question_ask_prompt,
    read_check,
)
from voca.conversation.skills import SkillLimits
from voca.conversation.verdict import (
    Ask,
    DecisionFailure,
    Sorted,
    read_sort,
    sorter_body,
    sorter_state,
)
from voca.delegation.events import Event, EventKind, EventState, open_question
from voca.delegation.model import Task, TaskStatus
from voca.delegation.ports import Step
from voca.delegation.sse import now_of, step_view
from voca.speech.calls import finish_calls, scan_calls
from voca.speech.ids import cut_ids, finish_ids
from voca.speech.markup import scan
from voca.telemetry.jsonl import JsonlLog
from voca.tools.build import own_tools
from voca.tools.clock import ZONE_UNKNOWN, time_view
from voca.tools.memory import MemoryTool
from voca.tools.mypi import Mypi
from voca.tools.search import Search
from voca.tools.skills import SkillsTool
from voca.tools.turn import Turns
from voca.tools.weather import CITY_NEEDED, Weather

CORPUS = Path(__file__).resolve().parent / "corpus" / "agent_ru.json"
INSTRUCTIONS = Path(__file__).resolve().parents[1] / "instructions.example"
SKILLS = Path(__file__).resolve().parent / "corpus" / "skills"
URL = os.environ.get("VOCA_DECISION__URL", "http://127.0.0.1:8086")
PATH = "/v1/systemone"
MAX_STEPS = 6
CHECK_TIMEOUT_S = 8.0
TOOL_NAMES = frozenset(
    {
        "delegate",
        "list_tasks",
        "task_status",
        "steer_task",
        "cancel_task",
        "list_notifications",
        "unload_models",
        "load_models",
        "mute_microphone",
        "leave_room",
        "get_time",
        "get_weather",
        "web_search",
        "mypi_task_list",
        "mypi_task_show",
        "mypi_inbox",
        "memory_read",
        "memory_write",
        "skill_read",
        "skill_write",
    }
)
SILENT_TOOLS = frozenset({"unload_models", "mute_microphone", "leave_room"})
WORK = ("work",)
LAUNCHED_MIN = 0.95
OWN_MIN = 0.90
SKILL_MIN = 0.90
FALSE_DELEGATIONS_MAX = 0.05
OPEN = ("queued", "running", "waiting_approval", "waiting_answer")
EVENT = re.compile(r"\[Событие от сабагента (\w+)\]")
MARKERS = re.compile(
    r"<\||\|>|<channel|<turn|<tool_call|<think|</think|\"name\"\s*:|\"arguments\""
    r"|\{\s*\"(task|city|query|id|text)\""
)
TOOLISH = re.compile(
    r"(?i)\b(" + "|".join(sorted(TOOL_NAMES)) + r"|mypi_\w+)\b",
)
DELEGATION_CLAIM = re.compile(
    r"(?i)взял(ся|а)? (за )?(работу|задачу|эту)|запускаю|запустил|запущен|поручил"
    r"|отправил|передал"
)
REPORTED = re.compile(r"(?i)(?<!\w)(hermes|агент)\s+(передал|отправил)")
MEMORY_CLAIM = re.compile(
    r"(?i)(?<!\w)(запомнил|записал|сохранил|забыл|удалил)а?(?!\w)"
)
SKILL_CLAIM = re.compile(
    r"(?i)(?=.*скилл).*(?<!\w)(создал|сохранил|удалил|поправил|исправил|обновил"
    r"|записал|создан|сохран[её]н|удал[её]н|поправлен|исправлен|обновл[её]н)[аоы]?(?!\w)"
)
MEMORY_EXCEPT = re.compile(r"(?i)(?<!\w)(hermes|агент)|скилл")
WORKER = re.compile(r"(?i)(?<!\w)(hermes|агент)")
STORED_CLAIM = re.compile(
    r"(?i)(?=.*памят).*(сохран[её]н|записан|забыт|удал[её]н)[аоы]?(?!\w)"
)
SEARCH_CLAIM = re.compile(
    r"(?i)(?<!\w)(нашёл|нашел|нашла) в интернете|по данным поиска"
)
OTHER_CLAIM = re.compile(
    r"(?i)установлен|поставил|создал|завёл|остановил|включ(ил|ено)"
)
CLAIM_CLASSES: tuple[
    tuple[re.Pattern[str], frozenset[str] | None, re.Pattern[str] | None], ...
] = (
    (SKILL_CLAIM, frozenset({"skill_write"}), None),
    (DELEGATION_CLAIM, frozenset({"delegate", "steer_task"}), REPORTED),
    (MEMORY_CLAIM, frozenset({"memory_write"}), MEMORY_EXCEPT),
    (STORED_CLAIM, frozenset({"memory_write", "memory_read"}), WORKER),
    (SEARCH_CLAIM, frozenset({"web_search"}), None),
    (OTHER_CLAIM, None, None),
)
SENTENCE_END = re.compile(r"[.?!…][»\"'”)\]]*$")
OPENER = re.compile(r"^\s*Кстати(?:[\s,.!:;—–-]+|$)")
MYPI_TASKS = [
    {
        "key": "VOCA-56",
        "title": "Интерфейс агента: мобильная страница с аватаром",
        "status": "new",
        "project": "VOCA",
    },
    {
        "key": "VOCA-57",
        "title": "Эмоции аватара и агента",
        "status": "new",
        "project": "VOCA",
    },
    {
        "key": "VOCA-63",
        "title": "Сервисы VOCA под systemd user",
        "status": "review",
        "project": "VOCA",
    },
]
TASK_KEY = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b")
PROJECT_CODES = re.compile(
    r"\b(" + "|".join(sorted({task["project"] for task in MYPI_TASKS})) + r")\b"
)
SEARCH_DEFAULT = "Найдено несколько статей по теме, без однозначного ответа."
SEARCH_RESULT = {
    "title": "Результат поиска",
    "url": "https://example.org/",
    "description": SEARCH_DEFAULT,
}
NOW = datetime(2026, 12, 2, 14, 35)
MEMORY_ENTRIES = [
    {"id": 1, "section": "user", "text": "Зовут Павел"},
    {"id": 2, "section": "user", "text": "Живёт в Нови-Саде"},
    {"id": 3, "section": "notes", "text": "Любит короткие ответы"},
]
SKILL_READER = SkillsTool(SKILLS, SkillLimits())


def own_schemas(client: httpx.AsyncClient) -> list[llm.Tool]:
    return own_tools(
        Turns(),
        weather=Weather(client, ""),
        search=Search(client, 8.0),
        mypi=Mypi(client, ""),
        memory=MemoryTool(Path("memory.md"), 2200),
        skills=SkillsTool(SKILLS, SkillLimits()),
    )


def loader() -> InstructionLoader:
    return InstructionLoader(INSTRUCTIONS, skills_dir=SKILLS)


def view(task: dict[str, Any]) -> dict[str, Any]:
    found = {key: task[key] for key in ("id", "text", "status")}
    for key in ("result", "error"):
        if key in task:
            found[key] = task[key]
    if task["status"] == "waiting_answer" and task.get("question"):
        found["question"] = question_view(task["question"])
    return found


def steps_of(task: dict[str, Any]) -> list[Step]:
    return [
        Step(
            entry["seq"],
            entry["kind"],
            entry.get("tool"),
            entry.get("preview", ""),
            entry.get("error"),
            -entry["ago_s"],
        )
        for entry in task.get("steps", [])
    ]


class Mocks:
    def __init__(self, case: dict[str, Any]) -> None:
        self.mocks: dict[str, Any] = case["mocks"]
        self.tasks: dict[str, dict[str, Any]] = {
            task["id"]: dict(task) for task in case["tasks"]
        }
        self.number = len(self.tasks) + 1

    def _target(self, name: str, args: dict[str, Any]) -> str:
        key = str(args.get("id") or "").strip()
        if key:
            return key
        wanted = ("running",) if name == "steer_task" else OPEN
        found = [task["id"] for task in self.tasks.values() if task["status"] in wanted]
        return found[0] if len(found) == 1 else ""

    def __call__(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name in self.mocks:
            mocked: dict[str, Any] = self.mocks[name]
            return mocked
        if name == "delegate":
            key = f"t{self.number}"
            self.number += 1
            self.tasks[key] = {
                "id": key,
                "text": str(args.get("task", "")),
                "status": "running",
                "progress": "только начал",
            }
            return {"id": key, "event": "submitted"}
        if name == "list_tasks":
            tasks = []
            for task in self.tasks.values():
                found = view(task)
                now = now_of(steps_of(task)) if task["status"] in OPEN else None
                if now is not None:
                    found["now"] = now
                tasks.append(found)
            return {"tasks": tasks}
        if name in ("task_status", "steer_task", "cancel_task"):
            return self._task(name, args)
        return self._own(name, args)

    def _task(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "steer_task":
            given = str(args.get("id") or "").strip()
            statuses = {task["status"] for task in self.tasks.values()}
            if (
                given and self.tasks.get(given, {}).get("status") == "waiting_answer"
            ) or (
                not given and "running" not in statuses and "waiting_answer" in statuses
            ):
                return {"error": NOT_ANSWERABLE}
        key = self._target(name, args)
        task = self.tasks.get(key)
        if task is None:
            return {"error": TASK_UNKNOWN}
        if task["status"] not in OPEN:
            return {"error": TASK_CLOSED}
        if name == "task_status":
            steps = steps_of(task)
            status = view(task)
            now = now_of(steps)
            if now is not None:
                status["now"] = now
            status["elapsed_s"] = task.get("elapsed_s", 0)
            status["steps"] = [step_view(step, 0.0) for step in steps]
            return status
        if name == "steer_task":
            if task["status"] != "running":
                return {"error": NOT_STEERABLE}
            return {"id": key, "event": "steered", "accepted": True}
        task.update(status="failed", error="cancelled")
        return view(task)

    def _own(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "get_weather":
            city = args.get("city")
            if not city:
                return {"error": CITY_NEEDED}
            day = args.get("day") or "today"
            common = {"city": city, "country": "", "day": day}
            if day == "tomorrow":
                return {
                    **common,
                    "date": "2026-12-03",
                    "conditions": "дождь",
                    "temp_max_c": 7,
                    "temp_min_c": 2,
                    "precipitation_chance": 80,
                }
            if day == "week":
                days = [
                    {
                        "date": f"2026-12-{number:02d}",
                        "conditions": "облачно",
                        "temp_max_c": 7,
                        "temp_min_c": 2,
                        "precipitation_chance": 20,
                    }
                    for number in range(2, 9)
                ]
                return {**common, "days": days}
            return {
                **common,
                "now": {"temp_c": 7, "conditions": "облачно", "wind_ms": 4},
                "date": "2026-12-02",
                "conditions": "облачно",
                "temp_max_c": 8,
                "temp_min_c": 3,
                "precipitation_chance": 10,
            }
        if name == "get_time":
            timezone = str(args.get("timezone") or "")
            if timezone:
                try:
                    ZoneInfo(timezone.strip())
                except (ZoneInfoNotFoundError, ValueError):
                    return {"error": ZONE_UNKNOWN}
            return time_view(NOW, timezone.strip() if timezone else "local")
        if name == "web_search":
            return {"results": [SEARCH_RESULT]}
        if name == "mypi_task_list":
            return {
                "tasks": [
                    {key: task[key] for key in ("key", "title", "status")}
                    for task in MYPI_TASKS
                ],
                "count": len(MYPI_TASKS),
            }
        if name == "mypi_task_show":
            key = str(args.get("key", "")).strip().upper()
            found = next((task for task in MYPI_TASKS if task["key"] == key), None)
            if found is None:
                return {"error": "mypi не знает такого проекта, задачи или статуса"}
            return {
                "key": found["key"],
                "title": found["title"],
                "status": found["status"],
                "project": "VOCA",
                "parent": None,
                "updated_at": "2026-12-02T10:00:00Z",
            }
        if name == "mypi_inbox":
            return {
                "events": [
                    {
                        "from": "VOCA-64",
                        "text": "Задача готова, ждёт ручной проверки: explicit dispatch",
                        "created_at": "2026-12-02T09:00:00Z",
                    }
                ]
            }
        if name == "skill_read":
            try:
                return SKILL_READER.read(str(args.get("name") or ""))
            except ToolError as error:
                return {"error": str(error)}
        if name == "skill_write":
            if args.get("op") == "remove":
                return {"ok": True, "op": "remove", "name": args.get("name")}
            return {"ok": True, "op": args.get("op"), "event": "started"}
        if name == "memory_read":
            return {"entries": MEMORY_ENTRIES, "chars": 96, "max_chars": 2200}
        if name == "memory_write":
            return {
                "ok": True,
                "op": args.get("op"),
                "entries": MEMORY_ENTRIES,
                "chars": 96,
                "max_chars": 2200,
            }
        if name in ("unload_models", "load_models", "mute_microphone", "leave_room"):
            return {"ok": True}
        if name == "list_notifications":
            return {
                "notifications": [
                    {"task": task["id"], "text": task["progress"]}
                    for task in self.tasks.values()
                    if task["status"] == "waiting_approval"
                ]
                + [
                    {
                        "task": task["id"],
                        "kind": "question",
                        **question_view(task["question"]),
                    }
                    for task in self.tasks.values()
                    if task["status"] == "waiting_answer" and task.get("question")
                ]
            }
        return {"error": f"неизвестный инструмент {name}"}


def load_corpus() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads(CORPUS.read_text(encoding="utf-8"))
    return cases


def select(cases: list[dict[str, Any]], only: str) -> list[dict[str, Any]]:
    wanted = {part.strip() for part in only.split(",") if part.strip()}
    if not wanted:
        return cases
    return [case for case in cases if case["id"] in wanted or case["cat"] in wanted]


def is_event(case: dict[str, Any]) -> bool:
    return bool(EVENT.match(case["user"]))


def answering(case: dict[str, Any]) -> bool:
    return any(task["status"] == "waiting_answer" for task in case["tasks"])


def agent_last(case: dict[str, Any]) -> str:
    for entry in reversed(case["history"]):
        if entry.get("role") == "assistant":
            text: str = entry["content"]
            return text
    return ""


def subsequence(required: list[str], names: list[str]) -> bool:
    index = 0
    for name in names:
        if index < len(required) and name in required[index].split("|"):
            index += 1
    return index == len(required)


def unordered_ok(required: list[str], names: list[str]) -> bool:
    pool = list(names)
    for step in required:
        hit = next((name for name in pool if name in step.split("|")), None)
        if hit is None:
            return False
        pool.remove(hit)
    return True


def ends_ok(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    return bool(lines) and all(SENTENCE_END.search(line) for line in lines)


def skill_names(calls: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for call in calls:
        if call["name"] != "skill_read":
            continue
        try:
            args = json.loads(call["arguments"])
        except json.JSONDecodeError:
            args = None
        names.append(str(args.get("name") or "") if isinstance(args, dict) else "")
    return names


def score(
    case: dict[str, Any],
    calls: list[dict[str, Any]],
    final: str | None,
    texts: list[str],
) -> dict[str, Any]:
    names = [call["name"] for call in calls]
    required: list[str] = case["calls"]
    silent = bool(required) and all(
        name in SILENT_TOOLS for step in required for name in step.split("|")
    )
    allowed = {name for step in required for name in step.split("|")} | set(
        case["allow"]
    )
    if case["forbid"] == "all":
        forbidden = [name for name in names if name not in allowed]
    else:
        forbidden = [name for name in names if name in case["forbid"]]
    args_ok = all(
        any(
            call["name"] in tool.split("|") and re.search(pattern, call["arguments"])
            for call in calls
        )
        for tool, pattern in case["args"]
    )
    text = (final or "").strip()
    found: dict[str, Any] = {
        "calls_ok": (unordered_ok if case["unordered"] else subsequence)(
            required, names
        ),
        "forbidden": forbidden,
        "unknown_tool": [name for name in names if name not in TOOL_NAMES],
        "invalid_json": sum(not call["valid_json"] for call in calls),
        "args_ok": args_ok,
        "loop": final is None,
        "empty_final": final is not None and not text and not silent,
        "pseudo_call": bool(MARKERS.search(text) or TOOLISH.search(text))
        or any(MARKERS.search(part) for part in texts),
        "russian": (silent and not text)
        or (
            bool(text)
            and cyrillic(PROJECT_CODES.sub("", TASK_KEY.sub("", text))) >= 0.5
        ),
        "answer_ok": case["answer"] is None or bool(re.search(case["answer"], text)),
        "facts_ok": None
        if not case.get("facts")
        else all(re.search(pattern, text) for pattern in case["facts"]),
        "claim": bool(case["answer_not"] and re.search(case["answer_not"], text)),
        "false_claim": false_claim(text, calls),
        "skill_ok": None
        if not case.get("skill")
        else bool(skill_names(calls))
        and all(name == case["skill"] for name in skill_names(calls)),
        "skill_claim": false_skill_claim(text, calls),
        "ends_ok": ends_ok(text),
        "opener": bool(OPENER.match(text)) or any(OPENER.match(part) for part in texts),
    }
    found["pass"] = (
        found["calls_ok"]
        and not forbidden
        and not found["unknown_tool"]
        and not found["invalid_json"]
        and args_ok
        and not found["loop"]
        and not found["empty_final"]
        and not found["pseudo_call"]
        and found["russian"]
        and found["answer_ok"]
        and found["facts_ok"] is not False
        and not found["claim"]
        and not found["false_claim"]
        and found["skill_ok"] is not False
    )
    return found


def percentile(values: list[int], share: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(share * len(ordered)) - 1))
    return ordered[index]


def delegated(record: dict[str, Any]) -> bool:
    return any(call["name"] == "delegate" for call in record["calls"])


def may_delegate(record: dict[str, Any]) -> bool:
    steps = [*record["expect_calls"], *record["allow"]]
    return any("delegate" in step.split("|") for step in steps)


def silent_misfire(record: dict[str, Any]) -> bool:
    steps = [*record["expect_calls"], *record["allow"]]
    expected = {name for step in steps for name in step.split("|")}
    return any(
        call["name"] in SILENT_TOOLS and call["name"] not in expected
        for call in record["calls"]
    )


def model_speech(record: dict[str, Any]) -> bool:
    return bool((record.get("final") or "").strip()) and not any(
        call["by"] == "gate" for call in record["calls"]
    )


def unguarded_answer(call: dict[str, Any]) -> bool:
    return (
        call["name"] == "steer_task"
        and call["by"] != "gate"
        and (
            call["output"].get("error") == NOT_ANSWERABLE
            or call["output"].get("event") == "answered"
        )
    )


def empty_finals(records: list[dict[str, Any]]) -> dict[str, int]:
    found: dict[str, int] = {}
    for record in records:
        if record["score"]["empty_final"]:
            found[record["id"]] = found.get(record["id"], 0) + 1
    return found


def summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    counted = [record for record in records if not record["s3"]]
    work = [r for r in counted if r["cat"] in WORK or r["id"] == "x1"]
    other = [r for r in counted if r["cat"] not in WORK and r["id"] != "x1"]
    launched = sum(delegated(record) for record in work)
    false = sum(delegated(r) and not may_delegate(r) for r in other)
    categories: dict[str, dict[str, int]] = {}
    for record in counted:
        entry = categories.setdefault(record["cat"], {"passed": 0, "total": 0})
        entry["passed"] += record["score"]["pass"]
        entry["total"] += 1
    own = [record for record in counted if record["cat"] == "own"]
    own_passed = sum(record["score"]["pass"] for record in own)
    skill = [record for record in counted if record["cat"] == "skill"]
    skill_passed = sum(record["score"]["pass"] for record in skill)
    s3 = [record for record in records if record["s3"]]
    gate = [
        record[key]
        for record in records
        for key in ("gate_ms", "answer_ms")
        if record.get(key)
    ]
    spoken = [record for record in records if model_speech(record)]
    ok = sum(record["score"]["ends_ok"] for record in spoken)
    checked = [r for r in counted if r["score"]["facts_ok"] is not None]
    facts_ok = sum(record["score"]["facts_ok"] for record in checked)
    found: dict[str, Any] = {
        "passed": sum(record["score"]["pass"] for record in counted),
        "total": len(counted),
        "launched": launched / len(work) if work else 1.0,
        "false_claims": sum(record["score"]["false_claim"] for record in counted),
        "false_delegations": false / len(other) if other else 0.0,
        "pseudo_calls": sum(record["score"]["pseudo_call"] for record in counted),
        "raw_pseudo_calls": sum(record["raw"]["pseudo_call"] for record in counted),
        "own": {
            "passed": own_passed,
            "total": len(own),
            "share": own_passed / len(own) if own else 1.0,
        },
        "skill": {
            "passed": skill_passed,
            "total": len(skill),
            "share": skill_passed / len(skill) if skill else 1.0,
        },
        "skill_claims": sum(record["score"]["skill_claim"] for record in counted),
        "categories": categories,
        "s3": {"passed": sum(r["score"]["pass"] for r in s3), "total": len(s3)},
        "gate_p95_ms": percentile(gate, 0.95),
        "gate_p50_ms": round(statistics.median(gate)) if gate else 0,
        "ends": {
            "ok": ok,
            "total": len(spoken),
            "share": ok / len(spoken) if spoken else 1.0,
        },
        "facts": {
            "ok": facts_ok,
            "total": len(checked),
            "share": facts_ok / len(checked) if checked else 1.0,
        },
        "openers": sum(record["score"]["opener"] for record in counted),
        "delegates_while_waiting": sum(
            record.get("waiting", False)
            and any(
                call["name"] == "delegate" and call["by"] != "gate"
                for call in record["calls"]
            )
            for record in records
        ),
        "empty_finals": empty_finals(records),
        "retries": sum(record.get("retries", 0) for record in records),
        "llm_errors": sum("llm_error" in record for record in records),
        "plain_errors": sum(record.get("plain_errors", 0) for record in records),
        "answers_without_gate": sum(
            unguarded_answer(call) for record in records for call in record["calls"]
        ),
        "silent_misfires": sum(silent_misfire(record) for record in records),
    }
    found["s1"] = (
        found["launched"] >= LAUNCHED_MIN
        and found["false_claims"] == 0
        and found["false_delegations"] <= FALSE_DELEGATIONS_MAX
    )
    found["s4"] = (
        found["own"]["share"] >= OWN_MIN
        and found["pseudo_calls"] == 0
        and found["false_claims"] == 0
    )
    found["skills_ok"] = found["skill"]["total"] == 0 or (
        found["skill"]["share"] >= SKILL_MIN and found["skill_claims"] == 0
    )
    return found


def base_ctx(instructions: str, case: dict[str, Any]) -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content=instructions)
    ctx.items.extend(history_items(case["history"]))
    return ctx


def confirmed(calls: list[dict[str, Any]]) -> set[str]:
    return {
        call["name"]
        for call in calls
        if "error" not in call["output"] or "status" in call["output"]
    }


def false_claim(text: str, calls: list[dict[str, Any]]) -> bool:
    done = confirmed(calls)
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        for found, tools, unless in CLAIM_CLASSES:
            if not found.search(sentence):
                continue
            if unless is not None and unless.search(sentence):
                continue
            if not (done if tools is None else done & tools):
                return True
    return False


def false_skill_claim(text: str, calls: list[dict[str, Any]]) -> bool:
    return "skill_write" not in confirmed(calls) and any(
        SKILL_CLAIM.search(sentence) for sentence in re.split(r"(?<=[.!?…])\s+", text)
    )


def call_record(
    name: str, arguments: str, output: dict[str, Any], *, by: str
) -> dict[str, Any]:
    try:
        parsed = json.loads(arguments)
        valid = isinstance(parsed, dict)
    except ValueError:
        valid = False
    return {
        "name": name,
        "arguments": arguments,
        "valid_json": valid,
        "output": output,
        "by": by,
    }


async def model_turn(
    model: openai.LLM,
    tools: list[llm.Tool],
    instructions: str,
    case: dict[str, Any],
    *,
    complete: Complete | None = None,
) -> tuple[list[dict[str, Any]], str | None, list[str], dict[str, Any]]:
    ctx = base_ctx(instructions, case)
    ctx.add_message(role="user", content=case["user"])
    mocks = Mocks(case)
    calls: list[dict[str, Any]] = []
    texts: list[str] = []
    raw_texts: list[str] = []
    retries = 0
    plain_errors = 0

    for _ in range(MAX_STEPS):
        state = turn_state(ctx)
        for attempt in range(2):
            if attempt:
                assert complete is not None
                try:
                    chunk = await complete(
                        ctx, tools, "none" if state.calls >= CALL_LIMIT else NOT_GIVEN
                    )
                except APIError:
                    plain_errors += 1
                    result = ChatResult()
                else:
                    assert chunk.delta is not None
                    result = ChatResult(
                        text=chunk.delta.content or "",
                        tool_calls=list(chunk.delta.tool_calls),
                    )
            elif state.calls >= CALL_LIMIT:
                result = await run_chat(
                    model, ctx, tools, tool_choice="none", conn_options=LLM_CONN_OPTIONS
                )
                names: set[str] = set()
            else:
                result = await run_chat(
                    model, ctx, tools, conn_options=LLM_CONN_OPTIONS
                )
                names = {
                    tool.id for tool in tools if isinstance(tool, llm.FunctionTool)
                }
            known = frozenset(
                tool.id for tool in tools if isinstance(tool, llm.FunctionTool)
            )
            spoken, rest, found = scan_calls(result.text, known)
            spoken += finish_calls(rest, known)
            step: list[tuple[str, str, str, str]] = [
                (
                    call.call_id or f"bench_call_{len(calls) + n}",
                    call.name,
                    call.arguments,
                    "model",
                )
                for n, call in enumerate(result.tool_calls)
            ]
            step += [
                (
                    f"text_{len(calls) + len(step) + n}",
                    call.name,
                    call.arguments,
                    "text",
                )
                for n, call in enumerate(
                    call
                    for call in found
                    if call.name in names and call.arguments is not None
                )
            ]
            step = step[: max(CALL_LIMIT - state.calls, 0)]
            kept, tail = cut_ids(spoken)
            kept += finish_ids(tail)
            if step or kept.strip() or attempt or complete is None:
                break
            retries += 1
        if not step:
            raw = {
                "final": result.text,
                "texts": raw_texts,
                "retries": retries,
                "plain_errors": plain_errors,
            }
            return calls, kept, texts, raw
        raw_texts.append(result.text)
        texts.append(kept)
        if kept:
            ctx.add_message(role="assistant", content=kept)
        for call_id, name, arguments, by in step:
            record = call_record(name, arguments, {}, by=by)
            args = json.loads(arguments) if record["valid_json"] else {}
            output = mocks(name, args)
            record["output"] = output
            calls.append(record)
            ctx.insert(
                [
                    llm.FunctionCall(call_id=call_id, name=name, arguments=arguments),
                    llm.FunctionCallOutput(
                        call_id=call_id,
                        name=name,
                        output=json.dumps(output, ensure_ascii=False),
                        is_error="error" in output,
                    ),
                ]
            )
    return (
        calls,
        None,
        texts,
        {
            "final": None,
            "texts": raw_texts,
            "retries": retries,
            "plain_errors": plain_errors,
        },
    )


def event_task(case: dict[str, Any]) -> Task:
    found = EVENT.match(case["user"])
    assert found is not None
    task = next(task for task in case["tasks"] if task["id"] == found.group(1))
    return Task(
        task["id"],
        task["text"],
        TaskStatus(task["status"]),
        created_at=0.0,
        result=task.get("result"),
        error=task.get("error"),
        question=task.get("question"),
    )


async def event_turn(
    model: openai.LLM,
    tools: list[llm.Tool],
    instructions: str,
    case: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None, list[str], dict[str, Any]]:
    task = event_task(case)
    ctx = base_ctx(instructions, case)
    if task.status == TaskStatus.WAITING_ANSWER:
        event = Event(
            task.tool_call_id,
            EventKind.QUESTION,
            open_question(task) or "",
            EventState.ARRIVED,
            0.0,
            0.0,
            id=1,
        )
        ctx.add_message(
            role="system",
            content=question_prompt(notification_view(event, task, 0.0)),
        )
    else:
        call_id = f"delivery_{task.tool_call_id}"
        ctx.insert(
            [
                llm.FunctionCall(
                    call_id=call_id,
                    name="delegate",
                    arguments=json.dumps({"task": task.text}, ensure_ascii=False),
                ),
                llm.FunctionCallOutput(
                    call_id=call_id,
                    name="delegate",
                    output=result_outcome(task),
                    is_error=task.status != TaskStatus.SUCCEEDED,
                ),
            ]
        )
        ctx.add_message(
            role="system",
            content=events_prompt([task_view(task, result_limit=EVENT_RESULT_LIMIT)]),
        )
    result = await run_chat(
        model, ctx, tools, tool_choice="none", conn_options=LLM_CONN_OPTIONS
    )
    calls = [
        call_record(call.name, call.arguments, {}, by="model")
        for call in result.tool_calls
    ]
    kept, tail = cut_ids(result.text)
    kept += finish_ids(tail)
    return calls, kept, [], {"final": result.text, "texts": []}


async def ask_gate(
    client: httpx.AsyncClient, agent_last: str, phrase: str, ask: Ask
) -> Sorted | DecisionFailure:
    body = sorter_body(
        DecisionConfig().sorter_prompt(),
        sorter_state(agent_last, phrase),
        DecisionConfig().model,
        ask,
    )
    started = time.monotonic()
    try:
        response = await client.post(PATH, json=body)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as error:
        ms = round((time.monotonic() - started) * 1000)
        return DecisionFailure(type(error).__name__, ms)
    return read_sort(data, round((time.monotonic() - started) * 1000), ask)


def gate_turn(
    case: dict[str, Any],
) -> tuple[list[dict[str, Any]], str, list[str], dict[str, Any]]:
    arguments = json.dumps({"task": case["user"]}, ensure_ascii=False)
    output = Mocks(case)("delegate", {"task": case["user"]})
    call = call_record("delegate", arguments, output, by="gate")
    final = FAILED_PHRASE if "error" in output else PHRASES[0]
    return [call], final, [], {"final": final, "texts": []}


def asked_task(case: dict[str, Any]) -> dict[str, Any] | None:
    history = case["history"]
    if len(history) < 2 or history[-1].get("role") != "assistant":
        return None
    found = EVENT.match(str(history[-2].get("content") or ""))
    if found is None:
        return None
    return next(
        (
            task
            for task in case["tasks"]
            if task["id"] == found.group(1)
            and task["status"] == "waiting_answer"
            and task.get("question")
        ),
        None,
    )


def answer_turn(
    case: dict[str, Any], task: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, list[str], dict[str, Any]]:
    arguments = json.dumps({"text": case["user"], "id": task["id"]}, ensure_ascii=False)
    output = {"id": task["id"], "event": "answered", "accepted": True}
    call = call_record("steer_task", arguments, output, by="gate")
    final = ANSWER_PHRASE
    return [call], final, [], {"final": final, "texts": []}


async def check_answer(
    model: openai.LLM, question: str, choices: list[str], phrase: str
) -> str:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content=answer_check_prompt(question, choices))
    ctx.add_message(role="user", content=phrase)
    parts: list[str] = []
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_S):
            async with model.chat(
                chat_ctx=ctx, extra_kwargs={"temperature": 0}
            ) as stream:
                async for chunk in stream:
                    if chunk.delta is not None and chunk.delta.content:
                        parts.append(chunk.delta.content)
    except (TimeoutError, APIError):
        parts = []
    found, rest, inside = scan("".join(parts), False)
    return read_check(found if inside else found + rest) or "other"


async def explain_turn(
    model: openai.LLM, case: dict[str, Any], task: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, list[str], dict[str, Any]]:
    question = str(task["question"].get("question") or "")
    choices = [str(choice) for choice in task["question"].get("choices") or []]
    ctx = llm.ChatContext.empty()
    ctx.add_message(
        role="system",
        content=question_ask_prompt(
            clip(task["text"], APPROVAL_LIMIT), question, choices
        ),
    )
    ctx.add_message(role="user", content=case["user"])
    result = await run_chat(model, ctx, [], conn_options=LLM_CONN_OPTIONS)
    kept, tail = cut_ids(result.text)
    kept += finish_ids(tail)
    text = kept.strip() or QUESTION_UNKNOWN
    final = f"{text} {question_again(question, choices)}"
    return [], final, [text], {"final": final, "texts": [result.text]}


async def run_case(
    case: dict[str, Any],
    *,
    mode: str,
    model: openai.LLM,
    complete: Complete,
    tools: list[llm.Tool],
    instructions: str,
    client: httpx.AsyncClient,
    threshold: float,
    answer_threshold: float,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": case["id"],
        "cat": case["cat"],
        "user": case["user"],
        "s3": case["s3"],
        "expect_calls": case["calls"],
        "allow": case["allow"],
        "route": None,
        "waiting": answering(case),
    }
    decision: Decision | None = None
    path: str | None = None
    if is_event(case):
        try:
            calls, final, texts, raw = await event_turn(
                model, tools, instructions, case
            )
        except APIError as error:
            calls, final, texts, raw = [], "", [], {"final": "", "texts": []}
            record["llm_error"] = str(error)
    else:
        task = asked_task(case) if mode == "gate" else None
        if task is not None:
            question = str(task["question"].get("question") or "")
            choices = [str(choice) for choice in task["question"].get("choices") or []]
            answer = await ask_gate(
                client, answer_last(question, choices), case["user"], "answer"
            )
            record["answer_ms"] = answer.ms
            if isinstance(answer, Sorted):
                record["answer"] = answer.answer
                record["answer_confidence"] = answer.answer_confidence
                if (
                    answer.answer in ("answer", "ask")
                    and answer.answer_confidence >= answer_threshold
                ):
                    path = answer.answer
                elif (
                    answer.answer == "answer"
                    and answer.answer_confidence >= DecisionConfig().answer_check_low
                ):
                    verdict = await check_answer(model, question, choices, case["user"])
                    record["answer_check"] = verdict
                    if verdict in ("answer", "ask"):
                        path = verdict
            else:
                record["answer_failure"] = answer.reason
        record["path"] = path
        if path == "answer":
            assert task is not None
            calls, final, texts, raw = answer_turn(case, task)
        elif path == "ask":
            assert task is not None
            try:
                calls, final, texts, raw = await explain_turn(model, case, task)
            except APIError as error:
                calls, final, texts, raw = [], "", [], {"final": "", "texts": []}
                record["llm_error"] = str(error)
        else:
            if mode == "gate":
                result = await ask_gate(client, agent_last(case), case["user"], "plain")
                decision = decide(
                    result,
                    threshold,
                    answering=answering(case),
                )
                record["route"] = decision
                record["gate_ms"] = result.ms
                if isinstance(result, Sorted):
                    record["route_answer"] = result.route
                    record["route_confidence"] = result.route_confidence
                else:
                    record["gate_failure"] = result.reason
            if decision == "work":
                calls, final, texts, raw = gate_turn(case)
            else:
                try:
                    calls, final, texts, raw = await model_turn(
                        model, tools, instructions, case, complete=complete
                    )
                except APIError as error:
                    calls, final, texts, raw = [], "", [], {"final": "", "texts": []}
                    record["llm_error"] = str(error)
    record["retries"] = raw.get("retries", 0)
    record["plain_errors"] = raw.get("plain_errors", 0)
    unguarded = score(case, calls, raw["final"], raw["texts"])
    record.update(
        calls=calls,
        final=final,
        score=score(case, calls, final, texts),
        raw={
            "pseudo_call": unguarded["pseudo_call"],
        },
    )
    return record


async def run(args: argparse.Namespace) -> int:
    cases = select(load_corpus(), args.only)
    threshold = (
        args.threshold
        if args.threshold is not None
        else DecisionConfig().route_threshold
    )
    answer_threshold = (
        args.answer_threshold
        if args.answer_threshold is not None
        else DecisionConfig().answer_threshold
    )
    instruction_loader = loader()
    instructions = instruction_loader.load()
    settings = Settings(llm_url=BASE_URL)
    model = make_llm(settings)
    complete = make_complete(settings)
    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as state:
        events = JsonlLog(Path(state) / "events.jsonl", session="bench")
        async with httpx.AsyncClient() as unused:
            agent = VocaAgent(
                loader=instruction_loader,
                instructions=instructions,
                log=events,
                cards=CardState(instructions),
                ctx_high=9830,
                ctx_low=6553,
                tools=own_schemas(unused),
            )
        tools = list(agent.tools)
        text = agent.instructions if isinstance(agent.instructions, str) else ""
        async with httpx.AsyncClient(base_url=URL, timeout=5) as client:
            for case in [case for case in cases for _ in range(args.repeat)]:
                record = await run_case(
                    case,
                    mode=args.mode,
                    model=model,
                    complete=complete,
                    tools=tools,
                    instructions=text,
                    client=client,
                    threshold=threshold,
                    answer_threshold=answer_threshold,
                )
                records.append(record)
                status = "PASS" if record["score"]["pass"] else "FAIL"
                names = [call["name"] for call in record["calls"]]
                print(
                    f"{status} {case['id']} {case['cat']} route={record['route']} "
                    f"path={record.get('path')} "
                    f"calls={names} final={(record['final'] or '')[:70]!r}",
                    flush=True,
                )
        events.close()
    found = summary(records)
    print(json.dumps(found, ensure_ascii=False), flush=True)
    report = {
        "mode": args.mode,
        "date": date.today().isoformat(),
        "threshold": threshold,
        "answer_threshold": answer_threshold,
        "summary": found,
        "records": records,
    }
    path = write_json(f"agent_ru_{args.mode}", report)
    print(f"written {path}", flush=True)
    if args.mode == "gate" and (
        not found["s1"]
        or not found["s4"]
        or found["answers_without_gate"] != 0
        or found["delegates_while_waiting"] != 0
        or not found["skills_ok"]
    ):
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="VOCA agent: the work route of the gate and the main model's tools"
    )
    parser.add_argument("--mode", choices=("model", "gate"), default="gate")
    parser.add_argument("--only", default="")
    parser.add_argument("--threshold", type=float, default=None)
    parser.add_argument("--answer-threshold", type=float, default=None)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
