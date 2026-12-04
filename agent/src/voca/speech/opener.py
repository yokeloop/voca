import re

OPENER = re.compile(r"^\s*Кстати(?:[\s,.!:;—–-]+|$)")


def strip_opener(text: str) -> tuple[str, str | None]:
    found = OPENER.match(text)
    if found is None:
        return text, None
    rest = text[found.end() :]
    if rest:
        rest = rest[:1].upper() + rest[1:]
    return rest, found.group().strip()
