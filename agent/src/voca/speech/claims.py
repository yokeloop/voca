import re

SUBJECT = "запрос"
CLAIMS = ("отправлен", "рассмотрени", "разрешен", "одобрен", "подтвержд", "отклон")
BOUNDARY = re.compile(r"[.!?…]+\s+")


def claim(sentence: str) -> bool:
    text = sentence.lower().replace("ё", "е")
    return SUBJECT in text and any(word in text for word in CLAIMS)


def cut_claims(buffer: str) -> tuple[str, str, list[str]]:
    kept: list[str] = []
    cut: list[str] = []
    start = 0
    for found in BOUNDARY.finditer(buffer):
        sentence = buffer[start : found.end()]
        start = found.end()
        if claim(sentence):
            cut.append(sentence.strip())
        else:
            kept.append(sentence)
    return "".join(kept), buffer[start:], cut


def finish_claims(rest: str) -> tuple[str, list[str]]:
    if claim(rest):
        return "", [rest.strip()]
    return rest, []
