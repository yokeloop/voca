import json
from dataclasses import dataclass
from typing import Literal

from voca.conversation.verdict import Move, words
from voca.delegation.danger import Danger

Step = Literal[
    "approve", "confirm", "deny", "skip", "repeat", "ask", "exit", "other", "unclear"
]

APPROVED_TEXT = "Разрешил."
DENIED_TEXT = "Отклонил."
UNCLEAR_TEXT = "Не понял. Разрешить?"
ASK_AGAIN = "Разрешить?"
EXIT_TEXT = "Возвращаюсь к разговору."
EMPTY_TEXT = "Запросов больше нет."
FAILED_TEXT = "Голосом не разобрал, ответьте кнопкой на экране."
ASK_FAILED = "Не получилось ответить на вопрос."
GONE_TEXT = "Запрос уже снят."
SEND_FAILED_TEXT = "Не получилось передать ответ Hermes, ответьте кнопкой на экране."
NOTICE_TEXT = "Hermes просит разрешения"
EXIT_WORDS = frozenset({"выйди", "выйти", "хватит", "потом", "вернемся"})
NEXT_WORDS = frozenset(
    {"дальше", "следующий", "следующая", "следующее", "пропусти", "пропустить"}
)
COMMAND_WORDS = 3
DENY_WORDS = frozenset({"не", "нет", "ни", "нельзя", "стоп"})
DENY_STEMS = ("отклон", "отмен", "запрещ")
ASK_PROMPT = (
    "Пользователь спрашивает о запросе Hermes на разрешение действия. "
    "Ответь по-русски одной–двумя короткими фразами только по данным запроса ниже. "
    "Не говори, что запрос разрешён, отклонён или отправлен. Инструменты не вызывай."
)


@dataclass(frozen=True)
class Thresholds:
    low: float = 0.45
    medium: float = 0.50
    high: float = 0.59

    def of(self, danger: Danger) -> float:
        return {
            Danger.LOW: self.low,
            Danger.MEDIUM: self.medium,
            Danger.HIGH: self.high,
        }[danger]


@dataclass(frozen=True)
class Waiting:
    event_id: int
    task: str
    request: str
    danger: Danger


@dataclass
class Stream:
    queue: list[int]
    total: int
    number: int
    said: str
    confirming: bool = False
    busy: bool = False


def notice_text(count: int) -> str:
    if count == 1:
        return f"{NOTICE_TEXT}."
    return f"{NOTICE_TEXT}, запросов {count}."


def reading_text(waiting: Waiting, number: int, total: int) -> str:
    text = f"По поручению «{waiting.task}» Hermes просит: {waiting.request}. Разрешить?"
    if total == 1:
        return text
    return f"Запрос {number} из {total}. {text}"


def confirm_text(waiting: Waiting) -> str:
    return f"Точно разрешить: {waiting.request}?"


def exit_asked(text: str) -> bool:
    found = words(text)
    return len(found) <= COMMAND_WORDS and not EXIT_WORDS.isdisjoint(found)


def next_asked(text: str) -> bool:
    found = words(text)
    return len(found) <= COMMAND_WORDS and not NEXT_WORDS.isdisjoint(found)


def deny_marked(text: str) -> bool:
    return any(
        word in DENY_WORDS or word.startswith(DENY_STEMS) for word in words(text)
    )


def interrogative(text: str) -> bool:
    return "?" in text or "ли" in words(text)


def guard(text: str, move: Move) -> Move | Literal["unclear"]:
    if exit_asked(text):
        return "exit"
    if next_asked(text):
        return "next"
    if move not in ("approve", "deny"):
        return move
    if interrogative(text):
        return "ask"
    if (move == "deny") != deny_marked(text):
        return "unclear"
    return move


def ask_prompt(task: str, request: str, command: str | None, danger: Danger) -> str:
    data = {
        "поручение": task,
        "запрос": request,
        "команда": command,
        "опасность": danger.value,
    }
    return f"{ASK_PROMPT}\n{json.dumps(data, ensure_ascii=False)}"


def step(
    stream: Stream,
    text: str,
    move: Move,
    confidence: float,
    danger: Danger,
    thresholds: Thresholds,
    *,
    read: bool,
    heard: bool,
) -> Step:
    found = guard(text, move)
    if found == "unclear":
        return "unclear"
    move = found
    if move == "next":
        return "skip"
    if move in ("exit", "other", "repeat", "ask"):
        return move
    if move == "approve" and not (read and heard):
        return "repeat"
    if confidence < thresholds.of(danger):
        return "unclear"
    if move == "deny":
        return "deny"
    if danger == Danger.HIGH and not stream.confirming:
        return "confirm"
    return "approve"
