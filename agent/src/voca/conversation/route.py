import random
from collections.abc import Callable, Sequence
from typing import Literal

from voca.conversation.explicit import MORE
from voca.conversation.verdict import DecisionFailure, Sorted, words

Decision = Literal["work", "steer"]

PAIRS = 3
SPEAKERS = {"user": "Пользователь", "assistant": "VOCA"}
PHRASES = (
    "Взял, передал агенту.",
    "Поручил, сообщу, когда будет готово.",
    "Передал Hermes, он уже работает.",
    "Хорошо, агент взялся, расскажу о результате.",
)
FAILED_PHRASE = "Не получилось поручить: Hermes сейчас недоступен."


def decide(
    result: Sorted | DecisionFailure | None,
    threshold: float,
    text: str,
    *,
    running: bool,
    answering: bool = False,
) -> Decision | None:
    if not isinstance(result, Sorted):
        return None
    if result.route != "work" or result.route_confidence < threshold:
        return None
    if answering:
        return "steer"
    if running and MORE.intersection(words(text)):
        return "steer"
    return "work"


def task_input(
    text: str,
    messages: Sequence[tuple[str, str]],
    open_tasks: Sequence[tuple[str, str, str]],
) -> str:
    lines = [text]
    if messages:
        lines += ["", "Контекст разговора:"]
        lines += [
            f"{SPEAKERS[role]}: {content}" for role, content in messages[-2 * PAIRS :]
        ]
    if open_tasks:
        lines += ["", "Открытые поручения:"]
        lines += [f"- {key} — {task} — {status}" for key, task, status in open_tasks]
    return "\n".join(lines)


def pick(
    pool: Sequence[str],
    last: str | None,
    choose: Callable[[Sequence[str]], str] = random.choice,
) -> str:
    return choose([phrase for phrase in pool if phrase != last])
