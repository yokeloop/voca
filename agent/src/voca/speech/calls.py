import functools
import json
import re
from dataclasses import dataclass

from voca.speech.markup import held

QUOTE = '<|"|>'
END = "<tool_call|>"
START = re.compile(
    r"(?:<\|tool_call>|<\|channel>)?(?:call:)?(?<![A-Za-z0-9_])([a-z_][a-z0-9_]*)\{"
)
STRAY = re.compile(r"<tool_call\|>|<\|tool_call>|<\|channel>|<\|\"\|>")
MARKERS = ("<|tool_call>", "<|channel>", END)
KEY = re.compile(r"\s*([a-z_][a-z0-9_]*)\s*:\s*")
PAIR = re.compile(r"\s*([a-z_][a-z0-9_]*)\s*[=:]\s*")
SEPARATOR = re.compile(r"\s*(?:,|\Z)")
TAILS = (
    re.compile(r"(?:<\|tool_call>|<\|channel>)(?:call:)?(?:[a-z_][a-z0-9_]*)?\Z"),
    re.compile(r"(?<![A-Za-z0-9])call:(?:[a-z_][a-z0-9_]*)?\Z"),
    re.compile(r"(?<![A-Za-z0-9_])[a-z_][a-z0-9_]*\Z"),
)


@dataclass(frozen=True)
class TextCall:
    name: str
    arguments: str | None


def parse_arguments(body: str) -> dict[str, object] | None:
    args: dict[str, object] = {}
    if not body.strip():
        return args
    index = 0
    while index < len(body):
        key = KEY.match(body, index)
        if key is None:
            return None
        index = key.end()
        if body.startswith(QUOTE, index):
            close = body.find(QUOTE, index + len(QUOTE))
            if close < 0:
                return None
            args[key.group(1)] = body[index + len(QUOTE) : close]
            separator = SEPARATOR.match(body, close + len(QUOTE))
            if separator is None:
                return None
            index = separator.end()
            continue
        comma = body.find(",", index)
        end = len(body) if comma < 0 else comma
        token = body[index:end].strip()
        try:
            args[key.group(1)] = json.loads(token)
        except ValueError:
            args[key.group(1)] = token
        index = end + 1
    return args


@functools.cache
def paren_start(names: frozenset[str]) -> re.Pattern[str] | None:
    if not names:
        return None
    alternatives = "|".join(re.escape(name) for name in sorted(names))
    return re.compile(
        r"(?:<\|tool_call>|<\|channel>)?(?:call:)?(?<![A-Za-z0-9_])("
        + alternatives
        + r")\("
    )


def parse_paren(body: str) -> dict[str, object] | None:
    args: dict[str, object] = {}
    if not body.strip():
        return args
    index = 0
    while index < len(body):
        key = PAIR.match(body, index)
        if key is None:
            return None
        index = key.end()
        if index < len(body) and body[index] in "\"'":
            quote = body[index]
            close = quote_end(body, index)
            if close is None:
                return None
            args[key.group(1)] = body[index + 1 : close].replace("\\" + quote, quote)
            separator = SEPARATOR.match(body, close + 1)
            if separator is None:
                return None
            index = separator.end()
            continue
        comma = body.find(",", index)
        end = len(body) if comma < 0 else comma
        token = body[index:end].strip()
        try:
            args[key.group(1)] = json.loads(token)
        except ValueError:
            args[key.group(1)] = token
        index = end + 1
    return args


def quote_end(buffer: str, index: int) -> int | None:
    quote = buffer[index]
    index += 1
    while index < len(buffer):
        if buffer[index] == "\\":
            index += 2
        elif buffer[index] == quote:
            return index
        else:
            index += 1
    return None


def paren_closing(buffer: str, index: int) -> int | None:
    value_start = False
    while index < len(buffer):
        char = buffer[index]
        if value_start and char in "\"'":
            close = quote_end(buffer, index)
            if close is None:
                return None
            index = close + 1
            value_start = False
            continue
        if char == ")":
            return index
        if char in "=:":
            value_start = True
        elif not char.isspace():
            value_start = False
        index += 1
    return None


def first_form(
    buffer: str, index: int, names: frozenset[str]
) -> tuple[re.Match[str], bool] | None:
    found = START.search(buffer, index)
    paren = paren_start(names)
    other = paren.search(buffer, index) if paren is not None else None
    if other is not None and (found is None or other.start() < found.start()):
        return other, True
    return (found, False) if found is not None else None


def pending(buffer: str) -> int:
    size = max((held(buffer, marker) for marker in MARKERS), default=0)
    for tail in TAILS:
        found = tail.search(buffer)
        if found:
            size = max(size, len(found.group(0)))
    return size


def closing(buffer: str, index: int) -> int | None:
    while index < len(buffer):
        if buffer.startswith(QUOTE, index):
            close = buffer.find(QUOTE, index + len(QUOTE))
            if close < 0:
                return None
            index = close + len(QUOTE)
        elif buffer[index] == "}":
            return index
        else:
            index += 1
    return None


def scan_calls(
    buffer: str, names: frozenset[str] = frozenset()
) -> tuple[str, str, list[TextCall]]:
    out: list[str] = []
    calls: list[TextCall] = []
    index = 0
    while True:
        form = first_form(buffer, index, names)
        if form is None:
            rest = buffer[index:]
            keep = len(rest) - pending(rest)
            out.append(rest[:keep])
            return STRAY.sub("", "".join(out)), rest[keep:], calls
        found, paren = form
        out.append(buffer[index : found.start()])
        close = (paren_closing if paren else closing)(buffer, found.end())
        if close is None:
            return STRAY.sub("", "".join(out)), buffer[found.start() :], calls
        body = buffer[found.end() : close]
        args = parse_paren(body) if paren else parse_arguments(body)
        arguments = None if args is None else json.dumps(args, ensure_ascii=False)
        calls.append(TextCall(found.group(1), arguments))
        index = close + 1
        if buffer.startswith(END, index):
            index += len(END)


def finish_calls(rest: str, names: frozenset[str] = frozenset()) -> str:
    form = first_form(rest, 0, names)
    if form is not None:
        rest = rest[: form[0].start()]
    return STRAY.sub("", rest)
