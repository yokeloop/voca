import re

SUBJECT = "запрос"
CLAIMS = ("отправлен", "рассмотрени", "разрешен", "одобрен", "подтвержд", "отклон")
ACTION = re.compile(r"(?<!\w)(поручил|передал|отправил|запустил|взял(?:ся|ась|а)? за)")
REPORTED = re.compile(r"(?<!\w)(hermes|агент)\s+(передал|отправил)")
MEMORY = re.compile(r"(?<!\w)(запомнил|записал|сохранил|забыл|удалил)а?(?!\w)")
STORED = re.compile(r"(?<!\w)(сохранен|записан|забыт|удален)[аоы]?(?!\w)")
MEMORY_WORD = "памят"
WORKER = re.compile(r"(?<!\w)(hermes|агент)")
SEARCH = re.compile(r"(?<!\w)(нашел|нашла) в интернете|по данным поиска")
DELEGATION = frozenset({"delegate", "steer_task"})
SEARCHED = frozenset({"web_search"})
MEMORIZED = frozenset({"memory_write", "memory_read"})
BOUNDARY = re.compile(r"[.!?…]+\s+")
CALL_ID = re.compile(r"\s*\bcall_\w+")


def claim(sentence: str, confirmed: frozenset[str]) -> bool:
    text = sentence.lower().replace("ё", "е")
    if SUBJECT in text and any(word in text for word in CLAIMS):
        return True
    if ACTION.search(text) and not REPORTED.search(text) and not confirmed & DELEGATION:
        return True
    memory = MEMORY.search(text) or (MEMORY_WORD in text and STORED.search(text))
    if memory and not WORKER.search(text) and not confirmed & MEMORIZED:
        return True
    return bool(SEARCH.search(text)) and not confirmed & SEARCHED


def cut_claims(buffer: str, confirmed: frozenset[str]) -> tuple[str, str, list[str]]:
    kept: list[str] = []
    cut: list[str] = []
    start = 0
    for found in BOUNDARY.finditer(buffer):
        sentence = buffer[start : found.end()]
        start = found.end()
        if claim(sentence, confirmed):
            cut.append(sentence.strip())
        else:
            kept.append(CALL_ID.sub("", sentence))
    return "".join(kept), buffer[start:], cut


def finish_claims(rest: str, confirmed: frozenset[str]) -> tuple[str, list[str]]:
    if claim(rest, confirmed):
        return "", [rest.strip()]
    return CALL_ID.sub("", rest), []
