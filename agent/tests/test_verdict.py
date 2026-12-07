from typing import Any

import pytest

from voca.config import DecisionConfig
from voca.conversation.verdict import (
    ANSWERS,
    CALLS,
    KINDS,
    MOVES,
    READS,
    ROUTES,
    DecisionFailure,
    Sorted,
    SorterPrompt,
    drop,
    named,
    read_sort,
    sorter_body,
    sorter_state,
)

SORTER = SorterPrompt(
    instructions="Что это за фраза пользователя?",
    criteria={"noise": "шум", "reply": "реплика"},
    keep_words=frozenset({"нет", "не", "ни", "стоп", "да", "давай"}),
    max_words=4,
    min_words=2,
    read_instructions="Просит зачитать?",
    read_criteria={name: f"зачитать {name}" for name in READS},
    stream_instructions="Что отвечает на запрос?",
    stream_criteria={name: f"ход {name}" for name in MOVES},
    route_instructions="Что нужно сделать?",
    route_criteria={name: f"путь {name}" for name in ROUTES},
    answer_instructions="Отвечает ли на вопрос Hermes?",
    answer_criteria={name: f"ответ {name}" for name in ANSWERS},
    call_instructions="Позвал ли агента?",
    call_criteria={name: f"зов {name}" for name in CALLS},
)
ROUTE = {
    "type": "choice",
    "instructions": "Что нужно сделать?",
    "criteria": {
        "work": "путь work",
        "quick": "путь quick",
        "talk": "путь talk",
        "steer": "путь steer",
        "end": "путь end",
    },
}
NOISE = Sorted("noise", 0.9, 30)
REPLY = Sorted("reply", 0.9, 30)
FAILED = DecisionFailure("timeout", 300)


def sort_answer(choice: Any = "noise", confidence: Any = 0.8) -> Any:
    return {
        "answers": {
            "kind": {"type": "choice", "choice": choice, "confidence": confidence},
        }
    }


def test_sorter_body_shape() -> None:
    state = {"последняя фраза агента": "", "фраза пользователя": "Угу."}
    body = sorter_body(SORTER, state, "d1-2B")
    assert body == {
        "model": "d1-2B",
        "state": state,
        "questions": {
            "kind": {
                "type": "choice",
                "instructions": "Что это за фраза пользователя?",
                "criteria": {"noise": "шум", "reply": "реплика"},
            },
            "route": ROUTE,
        },
    }
    assert list(body["questions"]["kind"]["criteria"]) == list(KINDS)
    assert sorter_body(SORTER, state, "d1-2B", "plain") == body


def test_sorter_body_read() -> None:
    state = sorter_state("Hermes просит разрешения.", "Зачитай.")
    assert state == {
        "последняя фраза агента": "Hermes просит разрешения.",
        "фраза пользователя": "Зачитай.",
    }
    body = sorter_body(SORTER, state, "d1-2B", ask="read")
    assert list(body["questions"]) == ["kind", "read", "route"]
    assert body["questions"]["read"] == {
        "type": "choice",
        "instructions": "Просит зачитать?",
        "criteria": {"read": "зачитать read", "other": "зачитать other"},
    }
    assert sorter_body(SORTER, state, "d1-2B", ask="plain") == sorter_body(
        SORTER, state, "d1-2B"
    )


def test_sorter_body_stream() -> None:
    state = sorter_state("Разрешить?", "Да.")
    body = sorter_body(SORTER, state, "d1-2B", ask="stream")
    assert body == {
        "model": "d1-2B",
        "state": state,
        "questions": {
            "stream": {
                "type": "choice",
                "instructions": "Что отвечает на запрос?",
                "criteria": {name: f"ход {name}" for name in MOVES},
            }
        },
    }
    assert list(body["questions"]["stream"]["criteria"]) == list(MOVES)


def test_body_adds_route_to_plain_and_read() -> None:
    state = sorter_state("", "Разбери логи.")
    plain = sorter_body(SORTER, state, "d1-2B", "plain")
    read = sorter_body(SORTER, state, "d1-2B", "read")
    assert list(plain["questions"]) == ["kind", "route"]
    assert list(read["questions"]) == ["kind", "read", "route"]
    assert plain["questions"]["route"] == ROUTE
    assert read["questions"]["route"] == ROUTE
    assert list(ROUTE["criteria"]) == list(ROUTES)


def test_body_without_route_flag() -> None:
    state = sorter_state("", "Разбери логи.")
    plain = sorter_body(SORTER, state, "d1-2B", "plain", route=False)
    read = sorter_body(SORTER, state, "d1-2B", "read", route=False)
    assert list(plain["questions"]) == ["kind"]
    assert list(read["questions"]) == ["kind", "read"]


def test_body_route_ask_only_route() -> None:
    state = sorter_state("", "Разбери логи.")
    body = sorter_body(SORTER, state, "d1-2B", "route")
    assert body == {"model": "d1-2B", "state": state, "questions": {"route": ROUTE}}


def test_stream_body_has_no_route() -> None:
    state = sorter_state("Разрешить?", "Да.")
    for route in (True, False):
        body = sorter_body(SORTER, state, "d1-2B", "stream", route=route)
        assert list(body["questions"]) == ["stream"]


def test_body_answer_ask_only_answer() -> None:
    state = sorter_state("Какой цвет выбрать: красный или синий?", "Синий.")
    for route in (True, False):
        body = sorter_body(SORTER, state, "d1-2B", "answer", route=route)
        assert body == {
            "model": "d1-2B",
            "state": state,
            "questions": {
                "answer": {
                    "type": "choice",
                    "instructions": "Отвечает ли на вопрос Hermes?",
                    "criteria": {
                        "answer": "ответ answer",
                        "ask": "ответ ask",
                        "other": "ответ other",
                    },
                }
            },
        }


def test_sorter_state_names() -> None:
    assert sorter_state("", "Вока, привет.", ("Вока", "Voca")) == {
        "последняя фраза агента": "",
        "фраза пользователя": "Вока, привет.",
        "имя агента": "Вока, Voca",
    }
    plain = {"последняя фраза агента": "", "фраза пользователя": "Привет."}
    assert sorter_state("", "Привет.") == plain
    assert sorter_state("", "Привет.", ()) == plain


def test_body_call_on_request() -> None:
    state = sorter_state("", "Вока, привет.", ("Вока", "Voca"))
    plain = sorter_body(SORTER, state, "d1-2B", "plain", call=True)
    read = sorter_body(SORTER, state, "d1-2B", "read", call=True)
    only = sorter_body(SORTER, state, "d1-2B", "plain", route=False, call=True)
    assert list(plain["questions"]) == ["kind", "route", "call"]
    assert list(read["questions"]) == ["kind", "read", "route", "call"]
    assert list(only["questions"]) == ["kind", "call"]
    assert plain["questions"]["call"] == {
        "type": "choice",
        "instructions": "Позвал ли агента?",
        "criteria": {"call": "зов call", "other": "зов other"},
    }
    without = sorter_body(SORTER, state, "d1-2B", "plain", call=False)
    assert without == sorter_body(SORTER, state, "d1-2B", "plain")
    assert "call" not in without["questions"]
    for ask in ("stream", "answer", "route"):
        assert sorter_body(SORTER, state, "d1-2B", ask, call=True) == sorter_body(
            SORTER, state, "d1-2B", ask
        )


def choice(name: Any, confidence: Any = 0.7) -> Any:
    return {"type": "choice", "choice": name, "confidence": confidence}


def test_read_sort_call() -> None:
    data = sort_answer("reply", 0.9)
    data["answers"]["call"] = choice("call", 0.8)
    assert read_sort(data, 40, call=True) == Sorted(
        "reply", 0.9, 40, call="call", call_confidence=0.8
    )
    assert read_sort(sort_answer("reply", 0.9), 40, call=True) == DecisionFailure(
        "bad_answer", 40
    )
    bad = sort_answer("reply", 0.9)
    bad["answers"]["call"] = choice("maybe")
    assert read_sort(bad, 40, call=True) == DecisionFailure("bad_answer", 40)
    data["answers"]["read"] = choice("read", 0.6)
    assert read_sort(data, 40, ask="read", call=True) == Sorted(
        "reply",
        0.9,
        40,
        read="read",
        read_confidence=0.6,
        call="call",
        call_confidence=0.8,
    )
    ignored = read_sort(data, 40)
    assert isinstance(ignored, Sorted)
    assert ignored.call is None


def test_read_sort_read() -> None:
    data = sort_answer("reply", 0.9)
    data["answers"]["read"] = choice("read", 0.8)
    assert read_sort(data, 40, ask="read") == Sorted(
        "reply", 0.9, 40, read="read", read_confidence=0.8
    )
    assert read_sort(sort_answer("reply"), 40, ask="read") == DecisionFailure(
        "bad_answer", 40
    )
    data["answers"]["read"] = choice("approve")
    assert read_sort(data, 40, ask="read") == DecisionFailure("bad_answer", 40)


def test_read_sort_stream() -> None:
    data = {"answers": {"stream": choice("next", 0.6)}}
    assert read_sort(data, 40, ask="stream") == Sorted(
        None, 0.0, 40, move="next", move_confidence=0.6
    )
    assert read_sort(sort_answer(), 40, ask="stream") == DecisionFailure(
        "bad_answer", 40
    )
    bad = {"answers": {"stream": choice("maybe")}}
    assert read_sort(bad, 40, ask="stream") == DecisionFailure("bad_answer", 40)


def test_read_sort_route_optional() -> None:
    data = sort_answer("reply", 0.9)
    assert read_sort(data, 40) == Sorted("reply", 0.9, 40)
    data["answers"]["route"] = choice("work", 0.8)
    assert read_sort(data, 40) == Sorted(
        "reply", 0.9, 40, route="work", route_confidence=0.8
    )
    data["answers"]["read"] = choice("read", 0.6)
    assert read_sort(data, 40, ask="read") == Sorted(
        "reply",
        0.9,
        40,
        read="read",
        read_confidence=0.6,
        route="work",
        route_confidence=0.8,
    )
    data["answers"]["route"] = choice("maybe", 0.8)
    assert read_sort(data, 40) == Sorted("reply", 0.9, 40)
    data["answers"]["route"] = choice("work", 1.5)
    assert read_sort(data, 40, ask="read") == Sorted(
        "reply", 0.9, 40, read="read", read_confidence=0.6
    )


def test_read_sort_route_required_for_route_ask() -> None:
    data = {"answers": {"route": choice("quick", 0.7)}}
    assert read_sort(data, 40, ask="route") == Sorted(
        None, 0.0, 40, route="quick", route_confidence=0.7
    )
    assert read_sort(sort_answer("reply"), 40, ask="route") == DecisionFailure(
        "bad_answer", 40
    )
    bad = {"answers": {"route": choice("later")}}
    assert read_sort(bad, 40, ask="route") == DecisionFailure("bad_answer", 40)


def test_read_sort_route_end() -> None:
    data = sort_answer("reply", 0.9)
    data["answers"]["route"] = choice("end", 0.85)
    assert read_sort(data, 40) == Sorted(
        "reply", 0.9, 40, route="end", route_confidence=0.85
    )


def test_read_sort_answer() -> None:
    data = {"answers": {"answer": choice("answer", 0.8)}}
    assert read_sort(data, 40, ask="answer") == Sorted(
        None, 0.0, 40, answer="answer", answer_confidence=0.8
    )
    asked = {"answers": {"answer": choice("ask", 0.7)}}
    assert read_sort(asked, 40, ask="answer") == Sorted(
        None, 0.0, 40, answer="ask", answer_confidence=0.7
    )
    assert read_sort(sort_answer("reply"), 40, ask="answer") == DecisionFailure(
        "bad_answer", 40
    )
    bad = {"answers": {"answer": choice("maybe")}}
    assert read_sort(bad, 40, ask="answer") == DecisionFailure("bad_answer", 40)


def test_drop_keeps_stream_answer() -> None:
    moved = Sorted(None, 0.0, 30, move="other", move_confidence=0.9)
    assert not drop("Угу.", moved, SORTER, speaking=True)


def test_read_sort_ok() -> None:
    assert read_sort(sort_answer(), 40) == Sorted("noise", 0.8, 40)
    assert read_sort(sort_answer("reply", 0.1), 40) == Sorted("reply", 0.1, 40)


@pytest.mark.parametrize(
    "data",
    [
        {},
        None,
        {"answers": {"kind": None}},
        sort_answer(choice="approve"),
        sort_answer(confidence=1.5),
        sort_answer(confidence=-0.1),
        sort_answer(confidence=True),
    ],
)
def test_read_sort_bad_shape(data: Any) -> None:
    assert read_sort(data, 9) == DecisionFailure("bad_answer", 9)


@pytest.mark.parametrize(
    "text", ["Угу.", "Yeah, yeah.", "Okay.", "Да-да.", "Ну вот я и."]
)
def test_drop_noise(text: str) -> None:
    assert drop(text, NOISE, SORTER, speaking=True)
    assert drop(text, NOISE, SORTER, speaking=False)


@pytest.mark.parametrize(
    "text", ["Стоп, не надо.", "Нет.", "Ага, давай.", "Ни в коем случае."]
)
def test_drop_keeps_anchored(text: str) -> None:
    assert not drop(text, NOISE, SORTER, speaking=True)


@pytest.mark.parametrize(
    "text",
    [
        "Все, хватит, хватит.",
        "Хватит поговорить.",
        "Хватит.",
        "Стой.",
        "Подожди.",
        "Погоди.",
        "Замолчи.",
        "Достаточно.",
        "Тихо.",
    ],
)
def test_drop_keeps_stop_commands(text: str) -> None:
    prompt = DecisionConfig().sorter_prompt()
    assert not drop(text, NOISE, prompt, speaking=True)
    if text == "Хватит.":
        assert not drop("Хватит.", FAILED, prompt, speaking=True)


@pytest.mark.parametrize("speaking", [True, False])
@pytest.mark.parametrize("result", [NOISE, FAILED])
def test_drop_keeps_lowercase_continuation(
    speaking: bool, result: Sorted | DecisionFailure
) -> None:
    assert not drop("в суперпродуктивити.", result, SORTER, speaking=speaking)


def test_drop_keeps_long_noise() -> None:
    assert not drop("Ну вот я и это.", NOISE, SORTER, speaking=True)


def test_drop_reply() -> None:
    assert not drop("Угу.", REPLY, SORTER, speaking=True)


def test_drop_failure_length_only_while_speaking() -> None:
    assert drop("Угу.", FAILED, SORTER, speaking=True)
    assert not drop("Угу.", FAILED, SORTER, speaking=False)
    assert not drop("Нет.", FAILED, SORTER, speaking=True)
    assert not drop("Расскажи подробнее", FAILED, SORTER, speaking=True)


@pytest.mark.parametrize(
    ("word", "found"),
    [
        ("вока", True),
        ("бока", True),
        ("вокa", True),
        ("вокал", True),
        ("ока", True),
        ("voca", True),
        ("woca", True),
        ("вокалист", False),
        ("бокал", False),
        ("привет", False),
    ],
)
def test_named_fuzzy(word: str, found: bool) -> None:
    assert named(word, frozenset({"вока", "voca"})) is found


@pytest.mark.parametrize(
    ("word", "found"),
    [
        ("джарвис", True),
        ("жарвис", True),
        ("джарвиз", True),
        ("джарвисс", True),
        ("jarvis", True),
        ("jarvys", True),
        ("дарвин", False),
        ("травис", False),
        ("привет", False),
    ],
)
def test_named_fuzzy_default(word: str, found: bool) -> None:
    assert named(word, frozenset({"джарвис", "jarvis"})) is found


def test_named_short_name_exact() -> None:
    assert named("кот", frozenset({"кот"}))
    assert not named("кит", frozenset({"кот"}))
    assert not named("кото", frozenset({"кот"}))
