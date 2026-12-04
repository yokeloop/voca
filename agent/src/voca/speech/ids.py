import re

BOUNDARY = re.compile(r"[.!?…]+\s+")
CALL_ID = re.compile(r"\s*\bcall_\w+")


def cut_ids(buffer: str) -> tuple[str, str]:
    kept: list[str] = []
    start = 0
    for found in BOUNDARY.finditer(buffer):
        kept.append(CALL_ID.sub("", buffer[start : found.end()]))
        start = found.end()
    return "".join(kept), buffer[start:]


def finish_ids(rest: str) -> str:
    return CALL_ID.sub("", rest)
