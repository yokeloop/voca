import json
import os
import random
from collections.abc import Callable, Sequence
from typing import Literal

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
ANSWER_PHRASE = "Передал ответ."
ANSWER_WORDS = 4
QUESTION_UNKNOWN = "Не знаю, Hermes этого не пояснил."
QUESTION_ASK_PROMPT = (
    "Hermes, выполняя поручение пользователя, задал ему вопрос, он ниже в JSON "
    "вместе с поручением и вариантами ответа, если они есть. Пользователь не "
    "отвечает, а спрашивает о самом вопросе. Ответь по-русски одной–двумя "
    "короткими фразами только по данным ниже; если в них нет ответа, честно "
    "скажи, что не знаешь. Если просят совета, можно сказать, какой вариант "
    "разумнее и почему, но не говори, что выбор сделан или передан Hermes. Сам "
    "вопрос не повторяй: агент повторит его. Инструменты не вызывай."
)


def decide(
    result: Sorted | DecisionFailure | None,
    threshold: float,
    *,
    answering: bool = False,
) -> Decision | None:
    if not isinstance(result, Sorted):
        return None
    if result.route != "work" or result.route_confidence < threshold:
        return None
    if answering:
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


def answer_last(question: str, choices: Sequence[str]) -> str:
    if not choices:
        return question
    return f"{question} Варианты: {', '.join(choices)}."


def question_again(question: str, choices: Sequence[str]) -> str:
    return f"Hermes спрашивает: {answer_last(question, choices)}"


def question_ask_prompt(task: str, question: str, choices: Sequence[str]) -> str:
    data = {"поручение": task, "вопрос": question, "варианты": list(choices)}
    return f"{QUESTION_ASK_PROMPT}\n{json.dumps(data, ensure_ascii=False)}"


def similar(word: str, head: str) -> bool:
    common = len(os.path.commonprefix([word, head]))
    return common >= 4 and common >= min(len(word), len(head)) - 2


def answer_choice(text: str, choices: Sequence[str]) -> str | None:
    said = words(text)
    if not said or len(said) > ANSWER_WORDS:
        return None
    found = []
    for choice in choices:
        heads = words(choice)
        if heads and any(similar(word, heads[0]) for word in said):
            found.append(choice)
    return found[0] if len(found) == 1 else None


RECENT_FILLERS = 5
FILLERS: dict[str, tuple[str, ...]] = {
    "time": (
        "Секунду.",
        "Сейчас посмотрю.",
        "Минутку.",
        "Сейчас скажу.",
        "Смотрю на часы.",
        "Одну секунду.",
    ),
    "weather": (
        "Секунду.",
        "Сейчас посмотрю.",
        "Смотрю прогноз.",
        "Минутку, проверю погоду.",
        "Сейчас узнаю погоду.",
        "Одну секунду.",
    ),
    "search": (
        "Секунду, поищу.",
        "Сейчас поищу.",
        "Ищу в интернете.",
        "Минутку, посмотрю в сети.",
        "Сейчас проверю.",
        "Одну секунду, ищу.",
    ),
    "mypi": (
        "Секунду.",
        "Сейчас посмотрю задачи.",
        "Минутку, проверю задачи.",
        "Смотрю задачи.",
        "Сейчас проверю.",
        "Одну секунду.",
    ),
    "memory": (
        "Секунду.",
        "Смотрю в памяти.",
        "Сейчас вспомню.",
        "Минутку.",
        "Сейчас посмотрю.",
        "Одну секунду.",
    ),
    "memory_write": (
        "Секунду.",
        "Минутку.",
        "Одну секунду.",
        "Сейчас.",
        "Мгновение.",
        "Сейчас сделаю.",
    ),
}


def pick_fresh(
    pool: Sequence[str],
    recent: Sequence[str],
    choose: Callable[[Sequence[str]], str] = random.choice,
) -> str:
    used = set(recent[-RECENT_FILLERS:])
    return choose([phrase for phrase in pool if phrase not in used])
