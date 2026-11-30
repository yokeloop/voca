import re
from collections.abc import Sequence
from dataclasses import dataclass

VERBS = frozenset(
    {
        "попроси",
        "попросите",
        "попросить",
        "поручи",
        "поручите",
        "поручить",
        "поставь",
        "поставьте",
        "поставить",
        "скажи",
        "скажите",
        "сказать",
        "отправь",
        "отправьте",
        "отправить",
    }
)
ADDRESSEE = re.compile(r"hermes\w*|[гх]?ермес\w*|агент[уа]")
PRONOUNS = frozenset({"его", "ему"})
MORE = frozenset({"еще", "тоже", "также"})
BREAKS = frozenset({"что", "как", "ли"})
WINDOW = 3


@dataclass(frozen=True)
class Request:
    text: str
    addressed: bool
    more: bool


def _found(text: str) -> Request | None:
    words = re.findall(r"\w+", text.lower().replace("ё", "е"))
    for index, word in enumerate(words):
        if word not in VERBS:
            continue
        window: list[str] = []
        for following in words[index + 1 : index + 1 + WINDOW]:
            if following in BREAKS:
                break
            window.append(following)
        addressed = any(ADDRESSEE.fullmatch(item) for item in window)
        more = bool(MORE.intersection(window)) and (
            addressed or bool(PRONOUNS.intersection(window))
        )
        if addressed or more:
            return Request(text, addressed, more)
    return None


def request(texts: Sequence[str]) -> Request | None:
    for text in reversed(texts):
        found = _found(text)
        if found is not None:
            return found
    return None


def tool_for(found: Request, *, running: bool) -> str | None:
    if running and found.more:
        return "steer_task"
    if found.addressed:
        return "delegate"
    return None
