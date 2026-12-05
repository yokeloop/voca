import json
from collections.abc import Sequence

from voca.conversation.route import (
    FAILED_PHRASE,
    FILLERS,
    PAIRS,
    PHRASES,
    QUESTION_ASK_PROMPT,
    answer_choice,
    answer_last,
    decide,
    pick,
    pick_fresh,
    question_again,
    question_ask_prompt,
    task_input,
)
from voca.conversation.verdict import DecisionFailure, Sorted

WORK = Sorted("reply", 0.9, 30, route="work", route_confidence=0.8)
TEXT = "Разбери последние коммиты voca и напиши, что сломано."


def test_decide_work_above_threshold() -> None:
    assert decide(WORK, 0.6) == "work"
    assert decide(WORK, 0.8) == "work"


def test_decide_below_threshold_none() -> None:
    assert decide(WORK, 0.85) is None
    quick = Sorted("reply", 0.9, 30, route="quick", route_confidence=0.99)
    assert decide(quick, 0.6) is None
    unasked = Sorted("reply", 0.9, 30)
    assert decide(unasked, 0.6) is None


def test_decide_failure_none() -> None:
    assert decide(DecisionFailure("timeout", 300), 0.6) is None
    assert decide(None, 0.6) is None


def test_decide_steer_is_none() -> None:
    steer = Sorted("reply", 0.9, 30, route="steer", route_confidence=0.9)
    assert decide(steer, 0.6) is None
    assert decide(steer, 0.6, answering=True) is None


def test_decide_work_while_running_is_work() -> None:
    assert decide(WORK, 0.6) == "work"


def test_decide_work_while_answering_is_steer() -> None:
    assert decide(WORK, 0.6, answering=True) == "steer"


def test_decide_answering_below_threshold_none() -> None:
    assert decide(WORK, 0.85, answering=True) is None


def test_task_input_sections_and_pair_limit() -> None:
    messages = [
        ("user" if number % 2 == 0 else "assistant", f"реплика {number}")
        for number in range(10)
    ]
    tasks = [("abc123", "Собери отчёт", "running")]
    lines = task_input(TEXT, messages, tasks).split("\n")
    assert lines[0] == TEXT
    assert lines[1:3] == ["", "Контекст разговора:"]
    dialogue = lines[3 : 3 + 2 * PAIRS]
    assert dialogue == [
        "Пользователь: реплика 4",
        "VOCA: реплика 5",
        "Пользователь: реплика 6",
        "VOCA: реплика 7",
        "Пользователь: реплика 8",
        "VOCA: реплика 9",
    ]
    assert lines[3 + 2 * PAIRS :] == [
        "",
        "Открытые поручения:",
        "- abc123 — Собери отчёт — running",
    ]


def test_task_input_words_only() -> None:
    empty: Sequence[tuple[str, str]] = []
    assert task_input(TEXT, empty, []) == TEXT


def test_pick_never_repeats_last() -> None:
    seen: list[Sequence[str]] = []

    def first(pool: Sequence[str]) -> str:
        seen.append(pool)
        return pool[0]

    assert pick(PHRASES, None, first) == PHRASES[0]
    assert pick(PHRASES, PHRASES[0], first) == PHRASES[1]
    assert PHRASES[0] not in seen[1]
    for _ in range(50):
        last = pick(PHRASES, PHRASES[2])
        assert last != PHRASES[2]
        assert last in PHRASES
    assert FAILED_PHRASE not in PHRASES


CHOICES = ["удалить (Recommended)", "переписать"]


def test_answer_choice_matches_word_forms() -> None:
    assert answer_choice("Удали", CHOICES) == "удалить (Recommended)"
    assert answer_choice("перепиши.", CHOICES) == "переписать"
    assert answer_choice("Давай, перепиши его", CHOICES) == "переписать"
    assert answer_choice("Синий?", ["Синий", "Красный"]) == "Синий"


def test_answer_choice_no_match() -> None:
    assert answer_choice("как дела", CHOICES) is None
    assert answer_choice("уд", CHOICES) is None
    assert answer_choice("Удали его, а потом прогони тесты", CHOICES) is None
    assert answer_choice("Удали", []) is None


def test_answer_choice_keeps_question_prefix() -> None:
    assert answer_choice("Почему синий?", ["Синий", "Красный"]) == "Синий"


def test_answer_choice_ambiguous() -> None:
    assert answer_choice("удали", ["удалить", "удалить всё"]) is None


def test_answer_last() -> None:
    assert (
        answer_last("Какой цвет выбрать?", ["красный", "синий"])
        == "Какой цвет выбрать? Варианты: красный, синий."
    )
    assert answer_last("Как назвать файл?", []) == "Как назвать файл?"


def test_question_again() -> None:
    assert (
        question_again("Какой цвет выбрать?", ["красный", "синий"])
        == "Hermes спрашивает: Какой цвет выбрать? Варианты: красный, синий."
    )
    assert question_again("Как назвать файл?", []) == (
        "Hermes спрашивает: Как назвать файл?"
    )


def test_question_ask_prompt() -> None:
    prompt = question_ask_prompt(
        "Выбери цвет", "Какой цвет выбрать?", ["красный", "синий"]
    )
    head, data = prompt.split("\n", 1)
    assert head == QUESTION_ASK_PROMPT
    assert json.loads(data) == {
        "поручение": "Выбери цвет",
        "вопрос": "Какой цвет выбрать?",
        "варианты": ["красный", "синий"],
    }
    assert "Какой цвет выбрать?" in data


def test_fillers_pools() -> None:
    assert set(FILLERS) == {
        "time",
        "weather",
        "search",
        "mypi",
        "memory",
        "memory_write",
    }
    for pool in FILLERS.values():
        assert len(set(pool)) >= 6
        for phrase in pool:
            assert phrase.endswith(".")
            assert not any("a" <= char.lower() <= "z" for char in phrase)


def test_pick_fresh_skips_last_five() -> None:
    pool = FILLERS["weather"]
    offered: list[Sequence[str]] = []

    def choose(options: Sequence[str]) -> str:
        offered.append(options)
        return options[0]

    assert pick_fresh(pool, list(pool[:5]), choose) == pool[5]
    assert offered == [[pool[5]]]


def test_pick_fresh_window_is_five() -> None:
    pool = FILLERS["weather"]
    offered: list[Sequence[str]] = []

    def choose(options: Sequence[str]) -> str:
        offered.append(options)
        return options[0]

    assert pick_fresh(pool, list(pool), choose) == pool[0]
    assert offered == [[pool[0]]]
