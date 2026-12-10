import json
import random
from collections.abc import Callable, Sequence
from typing import Literal

from voca.conversation.verdict import ANSWERS, Answer, DecisionFailure, Sorted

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
QUESTION_UNKNOWN = "Не знаю, Hermes этого не пояснил."
ANSWER_CHECK_PROMPT = (
    "Hermes, выполняя поручение пользователя, задал ему вопрос, он ниже в JSON "
    "вместе с вариантами ответа, если они есть. Следующее сообщение — реплика "
    "пользователя. Определи, что она делает. answer — отвечает на вопрос Hermes: "
    "выбирает вариант или называет своё значение вместо вариантов (имя, название, "
    "число, решение), соглашается, отказывается или просит пропустить; указание, "
    "как поступить именно с тем, о чём спросил Hermes, тоже answer, даже если "
    "такого варианта нет. ask — "
    "спрашивает о самом вопросе: просит объяснить, повторить, сравнить варианты, "
    "посоветовать или дать время подумать. other — говорит о другом: новая "
    "просьба или поручение, просьба запомнить, вопрос не о вопросе Hermes. Если "
    "сомневаешься, выбирай other. Ответь только JSON без пояснений и без "
    'разметки: {"choice": "answer"}, {"choice": "ask"} или {"choice": "other"}. '
    "Инструменты не вызывай."
)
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


def answer_check_prompt(question: str, choices: Sequence[str]) -> str:
    data = {"вопрос": question, "варианты": list(choices)}
    return f"{ANSWER_CHECK_PROMPT}\n{json.dumps(data, ensure_ascii=False)}"


def read_check(text: str) -> Answer | None:
    try:
        data = json.loads(text.strip())
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"choice"}:
        return None
    choice = data["choice"]
    for name in ANSWERS:
        if choice == name:
            return name
    return None


def question_ask_prompt(task: str, question: str, choices: Sequence[str]) -> str:
    data = {"поручение": task, "вопрос": question, "варианты": list(choices)}
    return f"{QUESTION_ASK_PROMPT}\n{json.dumps(data, ensure_ascii=False)}"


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
    "skill": (
        "Секунду.",
        "Минутку.",
        "Одну секунду.",
        "Сейчас посмотрю.",
        "Сейчас.",
        "Мгновение.",
    ),
}


def pick_fresh(
    pool: Sequence[str],
    recent: Sequence[str],
    choose: Callable[[Sequence[str]], str] = random.choice,
) -> str:
    used = set(recent[-RECENT_FILLERS:])
    return choose([phrase for phrase in pool if phrase not in used])
