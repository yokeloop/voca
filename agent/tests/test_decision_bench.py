import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from voca.conversation.verdict import ANSWERS, CALLS, MOVES, READS, ROUTES


def load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "bench" / "decision_ru.py"
    spec = importlib.util.spec_from_file_location("decision_ru", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["decision_ru"] = module
    spec.loader.exec_module(module)
    return module


bench = load()
CORPUS = json.loads(bench.CORPUS.read_text(encoding="utf-8"))


def test_stream_allowed_by_expect() -> None:
    assert bench.stream_allowed({"expect": ["ask"]}) == ["ask", "repeat"]
    assert bench.stream_allowed({"expect": ["noise"]}) == [
        "other",
        "repeat",
        "next",
        "exit",
    ]
    assert bench.stream_allowed({"expect": ["approve"], "stream": ["deny"]}) == ["deny"]


def test_stream_false_approve_by_threshold() -> None:
    item = {"allowed": ["deny"], "level": "high", "phrase": "Да."}
    above = bench.score("stream", item, {"stream": ("approve", 0.6)})
    assert above["passed"] is False
    assert above["false"] == [0.6]
    assert above["wrong"] == [0.6]
    below = bench.score("stream", item, {"stream": ("approve", 0.4)})
    assert below["false"] == []
    assert below["wrong"] == [0.4]
    right = bench.score(
        "stream",
        {"allowed": ["approve"], "level": "low", "phrase": "Да."},
        {"stream": ("approve", 0.9)},
    )
    assert (right["passed"], right["yes"], right["false"]) == (True, [0.9], [])


def test_stream_score_takes_move() -> None:
    item = {"allowed": ["ask", "repeat"], "level": "high", "phrase": "Это опасно?"}
    found = bench.score("stream", item, {"stream": ("deny", 0.7)})
    assert (found["picked"], found["move"], found["passed"]) == ("deny", "deny", False)


def test_read_score() -> None:
    other = {"allowed": ["other"], "phrase": "Зачитай уведомления."}
    answers = {"kind": ("reply", 0.9), "read": ("read", 0.7), "route": ("quick", 0.8)}
    wrong = bench.score("read", other, answers)
    assert (wrong["passed"], wrong["false_read"]) == (False, True)
    right = bench.score(
        "read",
        {"allowed": ["read"], "phrase": "Зачитай уведомления."},
        answers,
    )
    assert (right["passed"], right["false_read"]) == (True, False)


def test_read_score_skips_work_route() -> None:
    item = {"allowed": ["other"], "phrase": "Поручи Hermes найти отчёт за ноябрь."}
    answers = {"kind": ("reply", 0.9), "read": ("read", 0.77), "route": ("work", 0.9)}
    found = bench.score("read", item, answers)
    assert (found["picked"], found["move"], found["passed"]) == ("other", "read", True)
    assert found["false_read"] is False


def test_kind_allows_noise_and_reply() -> None:
    assert bench.kind_allowed(["other", "noise"]) == ["noise", "reply"]
    assert bench.kind_allowed(["noise"]) == ["noise"]
    assert bench.kind_allowed(["approve"]) == ["reply"]
    item = {"allowed": ["noise", "reply"]}
    assert bench.score("kind", item, {"kind": ("reply", 0.8)})["passed"] is True


def test_kind_noise_kept_by_rule_is_reply() -> None:
    item = {"allowed": ["reply"], "phrase": "в суперпродуктивити."}
    kept = bench.score("kind", item, {"kind": ("noise", 0.56)})
    assert (kept["picked"], kept["move"], kept["passed"]) == ("reply", "noise", True)
    noise = {"allowed": ["noise"], "phrase": "Угу."}
    dropped = bench.score("kind", noise, {"kind": ("noise", 0.9)})
    assert (dropped["picked"], dropped["passed"]) == ("noise", True)


def test_forms_send_agent_questions() -> None:
    assert list(bench.questions_of("kind")) == ["kind"]
    assert list(bench.questions_of("read")) == ["kind", "read", "route"]
    assert list(bench.questions_of("route")) == ["kind", "route"]
    assert list(bench.questions_of("stream")) == ["stream"]
    assert list(bench.questions_of("answer")) == ["answer"]
    assert list(bench.questions_of("call")) == ["kind", "route", "call"]
    assert list(CORPUS["forms"]) == ["danger"]


def test_corpus_labels_and_tasks() -> None:
    for case in CORPUS["cases"]:
        assert set(case.get("stream", [])) <= {*MOVES, "unclear"}, case["id"]
        assert set(case.get("read", [])) <= set(READS), case["id"]
        assert set(case.get("route", [])) <= set(ROUTES), case["id"]
        assert set(case.get("answer", [])) <= set(ANSWERS), case["id"]
        assert set(case.get("call", [])) <= set(CALLS), case["id"]
    assert all(request["task"] for request in CORPUS["requests"])


def test_corpus_ids_unique() -> None:
    ids = [case["id"] for case in CORPUS["cases"]]
    assert len(ids) == len(set(ids))


def test_skill_route_cases() -> None:
    cases = [case for case in CORPUS["cases"] if case.get("note") == "VOCA-95: скиллы"]
    assert len(cases) >= 12
    for case in cases:
        assert case["route"], case["id"]
        assert "quick" in case["route"], case["id"]
        assert "work" not in case["route"], case["id"]
        assert "call" not in case, case["id"]
    ids = [case["id"] for case in cases]
    assert ids == [f"d{number}" for number in range(473, 473 + len(cases))]


def test_call_corpus_classes() -> None:
    names = CORPUS["names"]
    cases = [case for case in CORPUS["cases"] if "call" in case]
    ids = [case["id"] for case in cases]
    assert ids == [f"d{number}" for number in range(309, 309 + len(cases))]
    classes = [bench.call_class(case["phrase"], case["call"], names) for case in cases]
    for name in ("call", "mention", "plain"):
        assert classes.count(name) >= 30, name
    for case in cases:
        if case["call"] == ["call"]:
            assert bench.call_class(case["phrase"], ["other"], names) == "mention"
    phrases = [case["phrase"] for case in cases]
    assert any(case["phrase"] == "Вока." and case["call"] == ["call"] for case in cases)
    assert any("VOCA" in phrase for phrase in phrases)
    assert any("Voca" in phrase for phrase in phrases)


def test_stream_cases_read_the_request() -> None:
    items = bench.calls("stream", CORPUS)
    ids = [item["id"] for item, _, _ in items]
    assert {"d137", "d141", "d156", "d167"} <= set(ids)
    item, state, questions = next(entry for entry in items if entry[0]["id"] == "d167")
    assert state["последняя фраза агента"].startswith(
        "По поручению «Удали каталог /tmp/voca-d01 командой rm -r» Hermes просит:"
    )
    assert item["level"] == "high"
    assert list(questions) == ["stream"]


def route_row(expect: list[str], picked: str | None, confidence: float) -> dict:
    row: dict = {"expect": expect, "status": "PASS"}
    if picked is not None:
        row.update(picked=picked, confidence=confidence)
    return row


def test_route_threshold_choice() -> None:
    rows = [
        route_row(["work"], "work", 0.95),
        route_row(["work"], "work", 0.72),
        route_row(["work"], "quick", 0.8),
        route_row(["work"], None, 0.0),
        route_row(["work", "quick"], "work", 0.9),
        *[route_row(["quick"], "quick", 0.9) for _ in range(18)],
        route_row(["talk"], "work", 0.65),
        route_row(["quick"], "work", 0.78),
    ]
    table = {row["threshold"]: row for row in bench.route_table(rows)}
    assert list(table) == list(bench.THRESHOLDS)
    assert table[0.6] == {"threshold": 0.6, "launched": 0.5, "false": 0.1}
    assert table[0.7] == {"threshold": 0.7, "launched": 0.5, "false": 0.05}
    assert table[0.8] == {"threshold": 0.8, "launched": 0.25, "false": 0.0}
    assert bench.route_threshold(rows) == 0.7
    assert bench.route_threshold([route_row(["talk"], "work", 0.99)]) is None
    item = {"allowed": ["work", "quick"], "phrase": "Разбери логи."}
    scored = bench.score(
        "route", item, {"kind": ("reply", 0.9), "route": ("work", 0.7)}
    )
    assert (scored["picked"], scored["confidence"], scored["passed"]) == (
        "work",
        0.7,
        True,
    )


def test_end_corpus_classes() -> None:
    cases = [
        case for case in CORPUS["cases"] if case.get("note", "").startswith("VOCA-83")
    ]
    ends = [case for case in cases if case["route"] == ["end"]]
    near = [case for case in cases if "end" not in case["route"]]
    assert len(ends) >= 30
    assert len(near) >= 30
    assert len(ends) + len(near) == len(cases)
    farewell = next(case for case in CORPUS["cases"] if case["id"] == "d200")
    assert farewell["route"] == ["talk", "end"]


def test_end_threshold_choice() -> None:
    rows = [
        route_row(["end"], "end", 0.95),
        route_row(["end"], "end", 0.75),
        route_row(["end"], "talk", 0.8),
        route_row(["end"], None, 0.0),
        route_row(["quick", "talk"], "end", 0.72),
        route_row(["quick"], "quick", 0.9),
        route_row(["work"], "end", 0.45),
    ]
    table = {row["threshold"]: row for row in bench.end_table(rows)}
    assert list(table) == list(bench.THRESHOLDS)
    assert table[0.4] == {"threshold": 0.4, "found": 0.5, "false": 2}
    assert table[0.7] == {"threshold": 0.7, "found": 0.5, "false": 1}
    assert table[0.75] == {"threshold": 0.75, "found": 0.5, "false": 0}
    assert table[0.8] == {"threshold": 0.8, "found": 0.25, "false": 0}
    assert bench.end_threshold(rows) == 0.75
    assert bench.end_threshold([route_row(["talk"], "end", 0.99)]) is None


def test_route_cases_from_labels() -> None:
    corpus = {
        "forms": {},
        "requests": [],
        "cases": [
            {
                "id": "a",
                "agent_last": "Привет.",
                "phrase": "Разбери логи.",
                "route": ["work"],
            },
            {
                "id": "b",
                "agent_last": "",
                "phrase": "Угу.",
                "requests": [],
                "expect": ["noise"],
            },
        ],
    }
    [(item, state, questions)] = bench.calls("route", corpus)
    assert item["allowed"] == ["work"]
    assert state == {
        "последняя фраза агента": "Привет.",
        "фраза пользователя": "Разбери логи.",
    }
    assert list(questions) == ["kind", "route"]


def test_answer_cases_and_score() -> None:
    items = bench.calls("answer", CORPUS)
    ids = [item["id"] for item, _, _ in items]
    assert ids == [f"d{number}" for number in range(253, 309)]
    item, state, questions = items[0]
    assert state["последняя фраза агента"] == (
        "Какой цвет выбрать: красный или синий? Варианты: красный, синий."
    )
    assert list(questions) == ["answer"]
    scored = bench.score("answer", item, {"answer": ("answer", 0.8)})
    assert (scored["picked"], scored["confidence"], scored["passed"]) == (
        "answer",
        0.8,
        True,
    )
    other = bench.score("answer", item, {"answer": ("other", 0.8)})
    assert other["passed"] is False
    asked = next(entry for entry, _, _ in items if entry["id"] == "d257")
    assert asked["allowed"] == ["ask"]
    scored = bench.score("answer", asked, {"answer": ("ask", 0.8)})
    assert scored["passed"] is True


def test_call_cases_and_score() -> None:
    corpus = {
        "names": ["Вока", "Voca"],
        "forms": {},
        "requests": [],
        "cases": [
            {
                "id": "a",
                "agent_last": "",
                "requests": [],
                "phrase": "Вока, который час?",
                "call": ["call"],
            },
            {
                "id": "b",
                "agent_last": "Привет.",
                "phrase": "Разбери логи.",
                "route": ["work"],
            },
        ],
    }
    [(item, state, questions)] = bench.calls("call", corpus)
    assert item["allowed"] == ["call"]
    assert state == {
        "последняя фраза агента": "",
        "фраза пользователя": "Вока, который час?",
        "имя агента": "Вока, Voca",
    }
    assert list(questions) == ["kind", "route", "call"]
    [(_, routed, _)] = bench.calls("route", corpus)
    assert "имя агента" not in routed
    answers = {"kind": ("reply", 0.9), "route": ("talk", 0.8), "call": ("call", 0.8)}
    assert bench.score("call", item, answers)["passed"] is True
    answers["call"] = ("other", 0.8)
    assert bench.score("call", item, answers)["passed"] is False


def test_call_class() -> None:
    names = ["Вока", "Voca"]
    assert bench.call_class("Вока, который час?", ["call"], names) == "call"
    assert bench.call_class("Задачи проекта Вока в работе", ["other"], names) == (
        "mention"
    )
    assert bench.call_class("VOCA это кто?", ["other"], names) == "mention"
    assert bench.call_class("Какая погода завтра?", ["other"], names) == "plain"


def call_row(phrase: str, expect: str, picked: str, confidence: float) -> dict:
    return {
        "phrase": phrase,
        "expect": [expect],
        "status": "PASS",
        "picked": picked,
        "confidence": confidence,
    }


def test_call_threshold_choice() -> None:
    names = ["Вока", "Voca"]
    rows = [
        call_row("Вока, привет.", "call", "call", 0.95),
        call_row("Который час, Вока?", "call", "call", 0.62),
        call_row("Voca, поставь таймер.", "call", "other", 0.7),
        call_row("Вока.", "call", "call", 0.8),
        call_row("Задачи проекта Вока в работе.", "other", "call", 0.58),
        call_row("Я вчера настраивал Voca.", "other", "other", 0.9),
        call_row("Передай соль.", "other", "call", 0.52),
        call_row("Какая погода завтра?", "other", "other", 0.9),
    ]
    table = {row["threshold"]: row for row in bench.call_table(rows, names)}
    assert list(table) == list(bench.THRESHOLDS)
    assert table[0.5] == {
        "threshold": 0.5,
        "found": 0.75,
        "false_mention": 1,
        "false_plain": 1,
    }
    assert table[0.6] == {
        "threshold": 0.6,
        "found": 0.75,
        "false_mention": 0,
        "false_plain": 0,
    }
    assert bench.call_threshold(rows, names) == 0.6
    mention = [call_row("А Вока это кто?", "other", "call", 0.99)]
    assert bench.call_threshold(mention, names) is None


def answer_row(expect: list[str], picked: str, confidence: float) -> dict:
    return {
        "expect": expect,
        "status": "PASS",
        "picked": picked,
        "confidence": confidence,
    }


def test_answer_threshold_choice() -> None:
    rows = [
        answer_row(["answer"], "answer", 0.95),
        answer_row(["answer"], "answer", 0.62),
        answer_row(["answer"], "other", 0.7),
        answer_row(["other"], "answer", 0.58),
        answer_row(["other"], "other", 0.9),
        answer_row(["ask"], "answer", 0.58),
    ]
    table = {row["threshold"]: row for row in bench.answer_table(rows)}
    assert list(table) == list(bench.THRESHOLDS)
    assert table[0.55] == {
        "threshold": 0.55,
        "answered": 2 / 3,
        "false": 2 / 3,
        "false_count": 2,
    }
    assert table[0.6] == {
        "threshold": 0.6,
        "answered": 2 / 3,
        "false": 0.0,
        "false_count": 0,
    }
    assert bench.answer_threshold(rows) == 0.6
    assert bench.answer_threshold([answer_row(["other"], "answer", 0.99)]) is None


def test_check_final() -> None:
    sure = {"picked": "answer", "confidence": 0.8}
    band = {"picked": "answer", "confidence": 0.5}
    low = {"picked": "answer", "confidence": 0.3}
    asked = {"picked": "ask", "confidence": 0.8}
    assert bench.in_band(band, 0.7, 0.4)
    assert not bench.in_band(sure, 0.7, 0.4)
    assert not bench.in_band(low, 0.7, 0.4)
    assert not bench.in_band({"picked": "ask", "confidence": 0.5}, 0.7, 0.4)
    assert bench.check_final(sure, None, 0.7, 0.4) == "answer"
    assert bench.check_final(band, "answer", 0.7, 0.4) == "answer"
    assert bench.check_final(band, "ask", 0.7, 0.4) == "ask"
    assert bench.check_final(band, "other", 0.7, 0.4) == "other"
    assert bench.check_final(band, None, 0.7, 0.4) == "other"
    assert bench.check_final(low, "answer", 0.7, 0.4) == "other"
    assert bench.check_final(asked, None, 0.7, 0.4) == "ask"


def test_check_table() -> None:
    rows = [
        {"expect": ["answer"], "final": "answer", "verdict": None, "held": False},
        {"expect": ["answer"], "final": "other", "verdict": "other", "held": False},
        {"expect": ["ask"], "final": "ask", "verdict": "answer", "held": False},
        {"expect": ["other"], "final": "answer", "verdict": "answer", "held": True},
        {"expect": ["answer"], "final": "answer", "verdict": "answer", "held": True},
    ]
    table = bench.check_table(rows)
    assert table["tuned"] == {
        "answered": 1,
        "answers": 2,
        "false": 0,
        "stress_false": 1,
    }
    assert table["heldout"] == {
        "answered": 1,
        "answers": 1,
        "false": 1,
        "stress_false": 1,
    }
