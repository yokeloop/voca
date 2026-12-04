from pathlib import Path
from typing import Any

from livekit.agents import ToolError

from voca.conversation.memory import (
    SECTIONS,
    Entry,
    Op,
    apply_ops,
    fits,
    parse_file,
    render_file,
)
from voca.conversation.memory_keeper import read_current, write_atomic

READ_FAILED = "Память не читается: файл недоступен или повреждён."
EMPTY_TEXT = "Пустой текст: скажи, что записать."
WRITE_FAILED = "Память не записана: ошибка файла."


class MemoryTool:
    def __init__(self, path: Path, max_chars: int) -> None:
        self.path = path
        self.max_chars = max_chars

    def read(self) -> dict[str, Any]:
        return self.describe(self.load())

    def write(
        self, op: str, text: str | None, section: str, entry_id: int | None
    ) -> dict[str, Any]:
        if op not in ("add", "replace", "remove"):
            raise ToolError(
                f"Неизвестная операция {op}: нужна add, replace или remove."
            )
        entries = self.load()
        clean = " ".join(text.split()) if text is not None else ""
        if op in ("add", "replace") and clean == "":
            raise ToolError(EMPTY_TEXT)
        if op == "add":
            if section not in SECTIONS:
                raise ToolError(f"Неизвестный раздел {section}: нужен user или notes.")
            change = Op("add", section=section, text=clean)
        else:
            if entry_id is None or entry_id not in {e.id for e in entries}:
                number = "" if entry_id is None else f" {entry_id}"
                raise ToolError(
                    f"Пункта{number} нет; сначала прочитай память инструментом memory_read."
                )
            change = Op(op, id=entry_id, text=clean if op == "replace" else None)
        body = render_file(apply_ops(entries, [change]))
        if op != "remove" and not fits(body, self.max_chars):
            raise ToolError(
                f"Память переполнена: не хватает {len(body) - self.max_chars} символов из {self.max_chars}; удали или сократи пункт и попробуй снова."
            )
        try:
            write_atomic(self.path, body + "\n")
        except OSError as error:
            raise ToolError(WRITE_FAILED) from error
        return {"ok": True, "op": op, **self.describe(parse_file(body))}

    def load(self) -> list[Entry]:
        try:
            return parse_file(read_current(self.path))
        except (OSError, UnicodeDecodeError) as error:
            raise ToolError(READ_FAILED) from error

    def describe(self, entries: list[Entry]) -> dict[str, Any]:
        return {
            "entries": [
                {"id": e.id, "section": e.section, "text": e.text} for e in entries
            ],
            "chars": len(render_file(entries)),
            "max_chars": self.max_chars,
        }
