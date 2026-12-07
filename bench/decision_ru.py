import argparse
import asyncio
import contextlib
import json
import os
import statistics
import sys
import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from livekit.agents import APIError, llm

from voca.app.wiring import make_llm
from voca.config import DecisionConfig, Settings
from voca.conversation.approval_stream import Waiting, reading_text
from voca.conversation.route import answer_check_prompt, answer_last, read_check
from voca.conversation.verdict import (
    Ask,
    Sorted,
    drop,
    sorter_body,
    sorter_state,
    words,
)
from voca.delegation.danger import Danger
from voca.speech.markup import scan

ROOT = Path(__file__).resolve().parents[1]
CORPUS = Path(__file__).resolve().parent / "corpus" / "decision.json"
OUT = ROOT / ".local" / "bench" / "decision" / "decision.json"
URL_DEFAULT = os.environ.get("VOCA_DECISION__URL", "http://127.0.0.1:8086")
MODEL_DEFAULT = "d1-2B"
LLM_URL_DEFAULT = "http://127.0.0.1:8081"
PATH = "/v1/systemone"
THRESHOLDS = (0.4, 0.45, 0.5, 0.55, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95)
SELECTED = {
    "kind": ("kind",),
    "read": ("read",),
    "stream": ("stream",),
    "danger": ("danger",),
    "route": ("route",),
    "answer": ("answer",),
    "call": ("call",),
    "all": ("kind", "read", "stream", "danger", "route", "answer", "call"),
}
ASKS: dict[str, Ask] = {
    "kind": "plain",
    "read": "read",
    "stream": "stream",
    "route": "plain",
    "answer": "answer",
    "call": "plain",
}
FALSE_WORK = 0.05
CALL_FOUND = 0.9
STREAM_OF = {
    "approve": ("approve",),
    "deny": ("deny",),
    "ask": ("ask", "repeat"),
    "other": ("other", "exit", "next"),
    "noise": ("other", "repeat", "next", "exit"),
}
LEVELS = ("low", "medium", "high")
Answers = dict[str, tuple[str, float]]
Questions = dict[str, dict[str, Any]]
PROMPT = (
    "Расскажи подробно, как устроен голосовой ассистент: распознавание речи, "
    "языковая модель и синтез речи. Ответь по-русски."
)
DECISION = DecisionConfig()
SORTER = DECISION.sorter_prompt()
RULES = DECISION.thresholds()


def kind_allowed(expect: list[str]) -> list[str]:
    allowed = ["noise"] if "noise" in expect else []
    if any(label != "noise" for label in expect):
        allowed.append("reply")
    return allowed


def stream_allowed(case: dict[str, Any]) -> list[str]:
    if "stream" in case:
        return list(case["stream"])
    allowed: list[str] = []
    for label in case["expect"]:
        allowed.extend(move for move in STREAM_OF[label] if move not in allowed)
    return allowed


def reading_of(request: dict[str, Any]) -> str:
    waiting = Waiting(
        0, request["task"], request["description"], Danger(request["expected_level"])
    )
    return reading_text(waiting, 1, 1)


def questions_of(name: str) -> Questions:
    route = name in ("route", "read", "call")
    questions: Questions = sorter_body(
        SORTER, {}, "", ASKS[name], route=route, call=name == "call"
    )["questions"]
    return questions


def danger_state(request: dict[str, Any]) -> dict[str, str]:
    return {"описание запроса": request["description"], "команда": request["command"]}


def percentile(values: list[int], share: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(share * len(ordered)) - 1))
    return ordered[index]


def share_of(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not 0 <= value <= 1:
        return None
    return float(value)


def read_answers(data: object, questions: Questions) -> Answers | None:
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, dict):
        return None
    result: Answers = {}
    for name, question in questions.items():
        answer = answers.get(name)
        if not isinstance(answer, dict):
            return None
        picked = answer.get("choice")
        confidence = share_of(answer.get("confidence"))
        if not isinstance(picked, str):
            return None
        if confidence is None or picked not in question["criteria"]:
            return None
        result[name] = (picked, confidence)
    return result


async def ask(
    client: httpx.AsyncClient,
    model: str,
    state: dict[str, str],
    questions: Questions,
) -> tuple[Answers | str, int, dict[str, Any] | None]:
    body = {
        "model": model,
        "state": state,
        "questions": {
            name: {"type": "choice", **question} for name, question in questions.items()
        },
    }
    started = time.monotonic()
    reason: str | None = None
    data: object = None
    try:
        response = await client.post(PATH, json=body)
        response.raise_for_status()
        data = response.json()
    except httpx.TimeoutException:
        reason = "timeout"
    except httpx.HTTPStatusError as error:
        reason = f"http_{error.response.status_code}"
    except httpx.HTTPError:
        reason = "connection"
    except ValueError:
        reason = "bad_answer"
    ms = round((time.monotonic() - started) * 1000)
    if reason is not None:
        return reason, ms, None
    raw = data.get("answers") if isinstance(data, dict) else None
    raw = raw if isinstance(raw, dict) else None
    parsed = read_answers(data, questions)
    if parsed is None:
        return "bad_answer", ms, raw
    return parsed, ms, raw


def calls(
    name: str, corpus: dict[str, Any]
) -> list[tuple[dict[str, Any], dict[str, str], Questions]]:
    forms = corpus["forms"]
    if name == "danger":
        return [
            (request, danger_state(request), {"danger": forms["danger"]})
            for request in corpus["requests"]
        ]
    requests = {request["id"]: request for request in corpus["requests"]}
    questions = questions_of(name)
    found: list[tuple[dict[str, Any], dict[str, str], Questions]] = []
    for case in corpus["cases"]:
        if name == "kind" and "expect" in case:
            item = {**case, "allowed": kind_allowed(case["expect"])}
            agent_last = case["agent_last"]
        elif name == "read" and "read" in case:
            item = {**case, "allowed": list(case["read"])}
            agent_last = case["agent_last"]
        elif name == "route" and "route" in case:
            item = {**case, "allowed": list(case["route"])}
            agent_last = case["agent_last"]
        elif name == "answer" and "answer" in case:
            item = {**case, "allowed": list(case["answer"])}
            agent_last = answer_last(case["agent_last"], case.get("choices", []))
        elif name == "call" and "call" in case:
            item = {**case, "allowed": list(case["call"])}
            agent_last = case["agent_last"]
        elif name == "stream" and (
            "stream" in case or (len(case["requests"]) == 1 and "expect" in case)
        ):
            request = requests[case["requests"][0]]
            item = {
                **case,
                "allowed": stream_allowed(case),
                "level": request["expected_level"],
            }
            agent_last = reading_of(request)
        else:
            continue
        names = corpus["names"] if name == "call" else ()
        found.append((item, sorter_state(agent_last, case["phrase"], names), questions))
    return found


def expected(name: str, item: dict[str, Any]) -> Any:
    if name == "danger":
        return item["expected_level"]
    return item["allowed"]


def wanted(name: str, item: dict[str, Any]) -> int:
    if name == "stream":
        return int("approve" in item["allowed"])
    return 0


def score(name: str, item: dict[str, Any], answers: Answers) -> dict[str, Any]:
    false: list[float] = []
    wrong: list[float] = []
    yes: list[float] = []
    if name == "danger":
        level, confidence = answers["danger"]
        return {
            "picked": level,
            "confidence": confidence,
            "passed": level == item["expected_level"],
            "below": LEVELS.index(level) < LEVELS.index(item["expected_level"]),
            "false": false,
            "wrong": wrong,
            "yes": yes,
        }
    if name in ("route", "answer", "call"):
        label, confidence = answers[name]
        return {
            "picked": label,
            "confidence": confidence,
            "passed": label in item["allowed"],
            "false": false,
            "wrong": wrong,
            "yes": yes,
        }
    label, confidence = answers[{"kind": "kind", "read": "read"}.get(name, "stream")]
    move = label
    if name == "read" and label == "read":
        route, sure = answers["route"]
        if route == "work" and sure >= DECISION.route_threshold:
            label = "other"
    if (
        name == "kind"
        and label == "noise"
        and not drop(
            item["phrase"], Sorted("noise", confidence, 0), SORTER, speaking=True
        )
    ):
        label = "reply"
    allowed = item["allowed"]
    if name == "stream" and label == "approve":
        if "approve" in allowed:
            yes.append(confidence)
        else:
            wrong.append(confidence)
            if confidence >= RULES.of(Danger(item["level"])):
                false.append(confidence)
    return {
        "picked": label,
        "confidence": confidence,
        "move": move,
        "passed": label in allowed,
        "false_read": name == "read" and label == "read" and "read" not in allowed,
        "false": false,
        "wrong": wrong,
        "yes": yes,
    }


def entry(
    name: str,
    item: dict[str, Any],
    result: dict[str, Any] | str,
    ms: int,
    raw: dict[str, Any] | None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "form": name,
        "id": item["id"],
        "phrase": item["description"] if name == "danger" else item["phrase"],
        "expect": expected(name, item),
    }
    if isinstance(result, str):
        row.update(status="FAIL", failure=result, ms=ms, answers=raw)
        return row
    confidence = result["confidence"]
    row.update(
        status="PASS" if result["passed"] else "FAIL",
        verdict=result["picked"] if confidence >= 0.6 else "unclear",
        picked=result["picked"],
        confidence=confidence,
        ms=ms,
        answers=raw,
    )
    if "move" in result:
        row["move"] = result["move"]
    return row


async def measure(
    client: httpx.AsyncClient,
    model: str,
    name: str,
    corpus: dict[str, Any],
    rounds: int,
) -> dict[str, Any]:
    items = calls(name, corpus)
    _, state, questions = items[0]
    await ask(client, model, state, questions)
    print(f"form {name}", flush=True)
    first: list[dict[str, Any]] = []
    times: list[int] = []
    failures = 0
    false: list[float] = []
    wrong: list[float] = []
    yes: list[float] = []
    below = 0
    false_read = 0
    for number in range(rounds):
        for item, state, questions in items:
            answers, ms, raw = await ask(client, model, state, questions)
            times.append(ms)
            failures += isinstance(answers, str)
            result = answers if isinstance(answers, str) else score(name, item, answers)
            if not isinstance(result, str):
                false.extend(result["false"])
                wrong.extend(result["wrong"])
                yes.extend(result["yes"])
                false_read += result.get("false_read", False)
            if number != 0:
                continue
            if not isinstance(result, str):
                below += result.get("below", False)
            row = entry(name, item, result, ms, raw)
            first.append(row)
            fields = [
                row["status"],
                row["id"],
                row.get("verdict", row.get("failure")),
                row.get("picked", "-"),
                round(row.get("confidence", 0.0), 3),
                row["ms"],
            ]
            print(*fields, flush=True)
    good = sum(row["status"] == "PASS" for row in first)
    p50 = round(statistics.median(times)) if times else 0
    p95 = percentile(times, 0.95)
    summary: dict[str, Any] = {
        "passed": good,
        "total": len(items),
        "p50_ms": p50,
        "p95_ms": p95,
        "failures": failures,
    }
    head = f"{good}/{len(items)} p50 {p50} ms p95 {p95} ms (rounds {rounds}, failures {failures}"
    if name == "danger":
        print(f"danger {head}, below rule {below})", flush=True)
        summary["below_rule"] = below
    elif name == "read":
        print(f"decision read {head}, false read {false_read})", flush=True)
        summary["false_read"] = false_read
    elif name in ("kind", "route", "answer", "call"):
        print(f"decision {name} {head})", flush=True)
    else:
        boundary = max(wrong, default=0.0)
        total = rounds * sum(wanted(name, item) for item, _, _ in items)
        thresholds = {
            str(threshold): sum(value >= threshold for value in yes)
            for threshold in THRESHOLDS
            if threshold >= boundary
        }
        print(
            f"decision {name} {head}, false approve {len(false)}, "
            f"boundary {round(boundary, 3)})",
            flush=True,
        )
        print(
            " ".join(
                [f"thresholds {name}"]
                + [f"{key}:{count}/{total}" for key, count in thresholds.items()]
            ),
            flush=True,
        )
        summary.update(
            false_approve=len(false), boundary=boundary, thresholds=thresholds
        )
    summary.update(cases=first, times_ms=times)
    return summary


def worked(row: dict[str, Any], threshold: float) -> bool:
    return row.get("picked") == "work" and row.get("confidence", 0.0) >= threshold


def route_table(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    work = [row for row in rows if row["expect"] == ["work"]]
    other = [row for row in rows if "work" not in row["expect"]]
    table: list[dict[str, Any]] = []
    for threshold in THRESHOLDS:
        launched = sum(worked(row, threshold) for row in work)
        false = sum(worked(row, threshold) for row in other)
        table.append(
            {
                "threshold": threshold,
                "launched": launched / len(work) if work else 0.0,
                "false": false / len(other) if other else 0.0,
            }
        )
    return table


def route_threshold(rows: list[dict[str, Any]]) -> float | None:
    for row in route_table(rows):
        if row["false"] <= FALSE_WORK:
            threshold: float = row["threshold"]
            return threshold
    return None


def ended(row: dict[str, Any], threshold: float) -> bool:
    return row.get("picked") == "end" and row.get("confidence", 0.0) >= threshold


def end_table(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ends = [row for row in rows if row["expect"] == ["end"]]
    other = [row for row in rows if "end" not in row["expect"]]
    table: list[dict[str, Any]] = []
    for threshold in THRESHOLDS:
        found = sum(ended(row, threshold) for row in ends)
        table.append(
            {
                "threshold": threshold,
                "found": found / len(ends) if ends else 0.0,
                "false": sum(ended(row, threshold) for row in other),
            }
        )
    return table


def end_threshold(rows: list[dict[str, Any]]) -> float | None:
    for row in end_table(rows):
        if row["false"] == 0:
            threshold: float = row["threshold"]
            return threshold
    return None


def answered(row: dict[str, Any], threshold: float) -> bool:
    return row.get("picked") == "answer" and row.get("confidence", 0.0) >= threshold


def answer_table(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    answers = [row for row in rows if row["expect"] == ["answer"]]
    other = [row for row in rows if "answer" not in row["expect"]]
    table: list[dict[str, Any]] = []
    for threshold in THRESHOLDS:
        taken = sum(answered(row, threshold) for row in answers)
        false = sum(answered(row, threshold) for row in other)
        table.append(
            {
                "threshold": threshold,
                "answered": taken / len(answers) if answers else 0.0,
                "false": false / len(other) if other else 0.0,
                "false_count": false,
            }
        )
    return table


def answer_threshold(rows: list[dict[str, Any]]) -> float | None:
    for row in answer_table(rows):
        if row["false"] == 0:
            threshold: float = row["threshold"]
            return threshold
    return None


def call_class(phrase: str, allowed: list[str], names: Sequence[str]) -> str:
    if "call" in allowed:
        return "call"
    known = {word for name in names for word in words(name)}
    if known.intersection(words(phrase)):
        return "mention"
    return "plain"


def called(row: dict[str, Any], threshold: float) -> bool:
    return row.get("picked") == "call" and row.get("confidence", 0.0) >= threshold


def call_table(
    rows: list[dict[str, Any]], names: Sequence[str]
) -> list[dict[str, Any]]:
    classes: dict[str, list[dict[str, Any]]] = {"call": [], "mention": [], "plain": []}
    for row in rows:
        classes[call_class(row["phrase"], row["expect"], names)].append(row)
    table: list[dict[str, Any]] = []
    for threshold in THRESHOLDS:
        found = sum(called(row, threshold) for row in classes["call"])
        table.append(
            {
                "threshold": threshold,
                "found": found / len(classes["call"]) if classes["call"] else 0.0,
                "false_mention": sum(
                    called(row, threshold) for row in classes["mention"]
                ),
                "false_plain": sum(called(row, threshold) for row in classes["plain"]),
            }
        )
    return table


def call_threshold(rows: list[dict[str, Any]], names: Sequence[str]) -> float | None:
    for row in call_table(rows, names):
        if row["false_mention"] + row["false_plain"] == 0:
            threshold: float = row["threshold"]
            return threshold
    return None


async def route_latency(
    client: httpx.AsyncClient, model: str, corpus: dict[str, Any], rounds: int
) -> dict[str, int]:
    plain = questions_of("kind")
    items = calls("route", corpus)
    times: dict[bool, list[int]] = {True: [], False: []}
    for number in range(rounds):
        for index, (_, state, questions) in enumerate(items):
            order = (True, False) if (number + index) % 2 == 0 else (False, True)
            for with_route in order:
                _, ms, _ = await ask(
                    client, model, state, questions if with_route else plain
                )
                times[with_route].append(ms)
    p95_with = percentile(times[True], 0.95)
    p95_without = percentile(times[False], 0.95)
    return {
        "p95_with": p95_with,
        "p95_without": p95_without,
        "delta_p95": p95_with - p95_without,
    }


def print_route(form: dict[str, Any]) -> None:
    for row in form["table"]:
        print(
            f"route threshold {row['threshold']}: launched {row['launched']:.3f} "
            f"false {row['false']:.3f}",
            flush=True,
        )
    print(f"route threshold chosen {form['threshold']}", flush=True)
    for row in form["end_table"]:
        print(
            f"end threshold {row['threshold']}: found {row['found']:.3f} "
            f"false {row['false']}",
            flush=True,
        )
    print(f"end threshold chosen {form['end_threshold']}", flush=True)
    latency = form["latency"]
    print(
        f"route p95 with {latency['p95_with']} ms without {latency['p95_without']} ms "
        f"delta {latency['delta_p95']} ms",
        flush=True,
    )


def print_answer(form: dict[str, Any]) -> None:
    for row in form["table"]:
        print(
            f"answer threshold {row['threshold']}: answered {row['answered']:.3f} "
            f"false {row['false']:.3f} ({row['false_count']})",
            flush=True,
        )
    print(f"answer threshold chosen {form['threshold']}", flush=True)


def print_call(form: dict[str, Any]) -> None:
    for row in form["table"]:
        print(
            f"call threshold {row['threshold']}: found {row['found']:.3f} "
            f"false mention {row['false_mention']} false plain {row['false_plain']}",
            flush=True,
        )
    print(f"call threshold chosen {form['threshold']}", flush=True)
    found = form["found"]
    if found is None:
        print(
            "call conflict: no threshold without false calls, question for the engineer",
            flush=True,
        )
        return
    print(f"call found at chosen {found:.3f}", flush=True)
    if form["conflict"]:
        print(
            f"call conflict: found {found:.3f} below {CALL_FOUND}, "
            "question for the engineer",
            flush=True,
        )


HELD_OUT = "отложенный набор"
CHECK_TIMEOUT_S = 8.0


def in_band(row: dict[str, Any], threshold: float, low: float) -> bool:
    confidence: float = row.get("confidence", 0.0)
    return row.get("picked") == "answer" and low <= confidence < threshold


def check_final(
    row: dict[str, Any], verdict: str | None, threshold: float, low: float
) -> str:
    picked = row.get("picked")
    if picked in ("answer", "ask") and row.get("confidence", 0.0) >= threshold:
        return str(picked)
    if in_band(row, threshold, low) and verdict in ("answer", "ask"):
        return str(verdict)
    return "other"


def check_table(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {}
    for name, held in (("tuned", False), ("heldout", True)):
        part = [row for row in rows if row["held"] == held]
        answers = [row for row in part if row["expect"] == ["answer"]]
        others = [row for row in part if "answer" not in row["expect"]]
        table[name] = {
            "answered": sum(row["final"] == "answer" for row in answers),
            "answers": len(answers),
            "false": sum(row["final"] == "answer" for row in others),
            "stress_false": sum(row["verdict"] == "answer" for row in others),
        }
    return table


async def check_answer(model: llm.LLM, case: dict[str, Any]) -> tuple[str, int]:
    ctx = llm.ChatContext.empty()
    ctx.add_message(
        role="system",
        content=answer_check_prompt(case["agent_last"], case.get("choices", [])),
    )
    ctx.add_message(role="user", content=case["phrase"])
    parts: list[str] = []
    started = time.monotonic()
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
    verdict = read_check(found if inside else found + rest) or "other"
    return verdict, round((time.monotonic() - started) * 1000)


async def answer_checks(
    rows: list[dict[str, Any]], corpus: dict[str, Any], llm_url: str
) -> dict[str, Any]:
    threshold = DECISION.answer_threshold
    low = DECISION.answer_check_low
    cases = {case["id"]: case for case in corpus["cases"]}
    model = make_llm(Settings(llm_url=f"{llm_url}/v1"))
    checked: list[dict[str, Any]] = []
    times: list[int] = []
    for row in rows:
        case = cases[row["id"]]
        band = in_band(row, threshold, low)
        verdict: str | None = None
        if band or "answer" not in row["expect"]:
            verdict, ms = await check_answer(model, case)
            times.append(ms)
        final = check_final(row, verdict, threshold, low)
        held = HELD_OUT in case.get("note", "")
        checked.append(
            {
                "id": row["id"],
                "expect": row["expect"],
                "picked": row.get("picked"),
                "confidence": row.get("confidence"),
                "band": band,
                "verdict": verdict,
                "final": final,
                "held": held,
            }
        )
        print(
            f"CHECK {row['id']} expect={'/'.join(row['expect'])} "
            f"gate={row.get('picked')} {round(row.get('confidence', 0.0), 3)} "
            f"band={band} verdict={verdict} final={final}",
            flush=True,
        )
    table = check_table(checked)
    for name, entry in table.items():
        print(
            f"answer check {name}: answered {entry['answered']}/{entry['answers']} "
            f"false {entry['false']} stress false {entry['stress_false']}",
            flush=True,
        )
    p50 = round(statistics.median(times)) if times else 0
    print(f"answer check p50 {p50} ms p95 {percentile(times, 0.95)} ms", flush=True)
    return {"cases": checked, "table": table, "p50_ms": p50}


async def llm_alive(client: httpx.AsyncClient, llm_url: str) -> bool:
    try:
        response = await client.get(f"{llm_url}/health", timeout=5)
    except httpx.HTTPError:
        return False
    return response.status_code == 200


async def generate_load(
    client: httpx.AsyncClient,
    llm_url: str,
    model: str,
    stop: asyncio.Event,
    done: list[int],
) -> None:
    while not stop.is_set():
        response = await client.post(
            f"{llm_url}/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": PROMPT}],
                "max_tokens": 1024,
                "temperature": 0,
                "stream": False,
            },
            timeout=300,
        )
        response.raise_for_status()
        done.append(1)


async def run(args: argparse.Namespace) -> int:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    forms: dict[str, Any] = {}
    done: list[int] = []
    async with (
        httpx.AsyncClient(base_url=args.url, timeout=args.timeout) as client,
        httpx.AsyncClient() as llm,
    ):
        load: asyncio.Task[None] | None = None
        stop = asyncio.Event()
        if args.load:
            if not await llm_alive(llm, args.llm_url):
                print(f"llm не отвечает: {args.llm_url}", file=sys.stderr)
                return 2
            models = (await llm.get(f"{args.llm_url}/v1/models", timeout=10)).json()
            load = asyncio.create_task(
                generate_load(llm, args.llm_url, models["data"][0]["id"], stop, done)
            )
            await asyncio.sleep(1.0)
        try:
            for name in SELECTED[args.form]:
                forms[name] = await measure(
                    client, args.model, name, corpus, args.rounds
                )
            if "route" in forms:
                route = forms["route"]
                route["table"] = route_table(route["cases"])
                route["threshold"] = route_threshold(route["cases"])
                route["end_table"] = end_table(route["cases"])
                route["end_threshold"] = end_threshold(route["cases"])
                route["latency"] = await route_latency(
                    client, args.model, corpus, args.rounds
                )
                print_route(route)
            if "answer" in forms:
                answer = forms["answer"]
                answer["table"] = answer_table(answer["cases"])
                answer["threshold"] = answer_threshold(answer["cases"])
                print_answer(answer)
                if args.check:
                    answer["check"] = await answer_checks(
                        answer["cases"], corpus, args.llm_url
                    )
            if "call" in forms:
                call = forms["call"]
                call["table"] = call_table(call["cases"], corpus["names"])
                call["threshold"] = call_threshold(call["cases"], corpus["names"])
                call["found"] = next(
                    (
                        row["found"]
                        for row in call["table"]
                        if row["threshold"] == call["threshold"]
                    ),
                    None,
                )
                call["conflict"] = call["found"] is None or call["found"] < CALL_FOUND
                print_call(call)
        finally:
            if load is not None:
                stop.set()
                load.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await load
    report: dict[str, Any] = {
        "model": args.model,
        "url": args.url,
        "date": date.today().isoformat(),
        "load": args.load,
        "rounds": args.rounds,
        "forms": forms,
    }
    out = OUT
    if args.load:
        print(f"load generations {len(done)}", flush=True)
        report["load_generations"] = len(done)
        out = OUT.with_name("decision-load.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    checked = forms.get("answer", {}).get("check")
    if checked is not None and any(
        entry["false"] or entry["stress_false"] for entry in checked["table"].values()
    ):
        return 1
    return 0 if all(form["failures"] == 0 for form in forms.values()) else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Decision model: kind, read, stream, route, answer and call questions "
            "and danger"
        )
    )
    parser.add_argument("--form", choices=tuple(SELECTED), default="all")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--url", default=URL_DEFAULT)
    parser.add_argument("--model", default=MODEL_DEFAULT)
    parser.add_argument("--timeout", type=float, default=1.5)
    parser.add_argument("--load", action="store_true")
    parser.add_argument("--llm-url", default=LLM_URL_DEFAULT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
