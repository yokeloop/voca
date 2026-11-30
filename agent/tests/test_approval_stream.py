import json

import pytest

from voca.conversation.approval_stream import (
    Stream,
    Thresholds,
    Waiting,
    ask_prompt,
    confirm_text,
    exit_asked,
    guard,
    notice_text,
    reading_text,
    step,
)
from voca.conversation.verdict import Move
from voca.delegation.danger import Danger

WAITING = Waiting(7, "Удали каталог /tmp/x", "рекурсивное удаление", Danger.HIGH)
RULES = Thresholds()


def fresh() -> Stream:
    return Stream(queue=[7], total=1, number=1, said="")


def run(
    move: Move,
    confidence: float = 0.9,
    danger: Danger = Danger.LOW,
    *,
    read: bool = True,
    heard: bool = True,
    stream: Stream | None = None,
    text: str | None = None,
) -> str:
    if text is None:
        text = "Нет." if move == "deny" else "Да."
    return step(
        stream or fresh(),
        text,
        move,
        confidence,
        danger,
        RULES,
        read=read,
        heard=heard,
    )


def test_notice_text() -> None:
    assert notice_text(1) == "Hermes просит разрешения."
    assert notice_text(2) == "Hermes просит разрешения, запросов 2."


def test_reading_text() -> None:
    assert reading_text(WAITING, 1, 1) == (
        "По поручению «Удали каталог /tmp/x» Hermes просит: "
        "рекурсивное удаление. Разрешить?"
    )
    assert reading_text(WAITING, 2, 2) == (
        "Запрос 2 из 2. По поручению «Удали каталог /tmp/x» Hermes просит: "
        "рекурсивное удаление. Разрешить?"
    )
    assert confirm_text(WAITING) == "Точно разрешить: рекурсивное удаление?"


def test_exit_words() -> None:
    assert exit_asked("давай потом")
    assert exit_asked("Вернёмся к разговору")
    assert not exit_asked("да")
    assert not exit_asked("Подтверждаю, и скажи потом, сколько времени.")


def test_ask_prompt() -> None:
    prompt = ask_prompt("Удали", "рекурсивное удаление", "rm -r /tmp/x", Danger.HIGH)
    head, data = prompt.split("\n")
    assert head.startswith("Пользователь спрашивает о запросе Hermes")
    assert json.loads(data) == {
        "поручение": "Удали",
        "запрос": "рекурсивное удаление",
        "команда": "rm -r /tmp/x",
        "опасность": "high",
    }


@pytest.mark.parametrize(
    ("move", "expected"),
    [
        ("exit", "exit"),
        ("other", "other"),
        ("next", "skip"),
        ("repeat", "repeat"),
        ("ask", "ask"),
    ],
)
def test_moves_without_threshold(move: Move, expected: str) -> None:
    assert run(move, 0.1, Danger.HIGH, read=False, heard=False) == expected


def test_approve_needs_reading_heard() -> None:
    assert run("approve", read=False) == "repeat"
    assert run("approve", heard=False) == "repeat"
    assert run("approve") == "approve"


def test_high_needs_confirmation() -> None:
    stream = fresh()
    assert run("approve", danger=Danger.HIGH, stream=stream) == "confirm"
    stream.confirming = True
    assert run("approve", danger=Danger.HIGH, stream=stream) == "approve"


def test_deny() -> None:
    assert run("deny", 0.6, Danger.HIGH) == "deny"
    assert run("deny", 0.5, Danger.HIGH) == "unclear"
    assert run("deny", 0.9, read=False, heard=False) == "deny"


@pytest.mark.parametrize(
    ("danger", "below", "at"),
    [
        (Danger.LOW, 0.44, 0.45),
        (Danger.MEDIUM, 0.49, 0.50),
        (Danger.HIGH, 0.58, 0.59),
    ],
)
def test_thresholds(danger: Danger, below: float, at: float) -> None:
    confirmed = Stream(queue=[7], total=1, number=1, said="", confirming=True)
    assert run("approve", below, danger, stream=confirmed) == "unclear"
    assert run("approve", at, danger, stream=confirmed) == "approve"
    assert RULES.of(danger) == at


@pytest.mark.parametrize(
    ("text", "move", "expected"),
    [
        ("Хватит.", "deny", "exit"),
        ("Давай вернёмся.", "approve", "exit"),
        ("Это опасно?", "deny", "ask"),
        ("Безопасно ли это", "approve", "ask"),
        ("Ну, наверное.", "deny", "unclear"),
        ("Нет, не надо.", "deny", "deny"),
        ("Стоп, стоп.", "deny", "deny"),
        ("Отклоняю.", "deny", "deny"),
        ("Да, не трогай.", "approve", "unclear"),
        ("Да, давай.", "approve", "approve"),
        ("А что он запустит?", "ask", "ask"),
        ("Дальше.", "next", "next"),
        ("Подтверждаю, и скажи потом, сколько времени.", "approve", "approve"),
        ("Следующий.", "approve", "next"),
        ("Пропусти этот.", "deny", "next"),
        ("Давай следующая", "other", "next"),
    ],
)
def test_guard(text: str, move: Move, expected: str) -> None:
    assert guard(text, move) == expected


def test_step_applies_guard() -> None:
    assert run("deny", text="Пропусти этот.") == "skip"
    assert run("approve", text="Это опасно?") == "ask"
    assert run("approve", text="Хватит.") == "exit"
    assert run("approve", 0.9, text="Да, не надо.") == "unclear"
