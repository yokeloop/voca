import stat
from pathlib import Path

import pytest
from livekit.agents import ToolError

from voca.tools.memory import MemoryTool

FILE = "## О пользователе\n- Зовут Павел\n\n## Заметки\n- Любит чай\n"


def tool(tmp_path: Path, text: str | None = FILE, max_chars: int = 2200) -> MemoryTool:
    path = tmp_path / "memory.md"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    return MemoryTool(path, max_chars)


def test_read_missing_file(tmp_path: Path) -> None:
    result = tool(tmp_path, None).read()
    assert result["entries"] == []
    assert result["max_chars"] == 2200
    assert not (tmp_path / "memory.md").exists()


def test_read_empty_file(tmp_path: Path) -> None:
    assert tool(tmp_path, "").read()["entries"] == []


def test_read_entries(tmp_path: Path) -> None:
    result = tool(tmp_path).read()
    assert result["entries"] == [
        {"id": 1, "section": "user", "text": "Зовут Павел"},
        {"id": 2, "section": "notes", "text": "Любит чай"},
    ]
    assert result["chars"] == len(FILE.rstrip("\n"))


def test_add_appends_to_section(tmp_path: Path) -> None:
    memory = tool(tmp_path)
    result = memory.write("add", "  Живёт   в Нови-Саде ", "user", None)
    assert result["ok"] is True
    assert result["op"] == "add"
    assert result["entries"] == [
        {"id": 1, "section": "user", "text": "Зовут Павел"},
        {"id": 2, "section": "user", "text": "Живёт в Нови-Саде"},
        {"id": 3, "section": "notes", "text": "Любит чай"},
    ]
    text = memory.path.read_text(encoding="utf-8")
    assert text == (
        "## О пользователе\n- Зовут Павел\n- Живёт в Нови-Саде\n\n"
        "## Заметки\n- Любит чай\n"
    )
    assert stat.S_IMODE(memory.path.stat().st_mode) == 0o600


def test_add_creates_file(tmp_path: Path) -> None:
    memory = tool(tmp_path, None)
    memory.write("add", "Любит кофе", "notes", None)
    assert memory.read()["entries"] == [
        {"id": 1, "section": "notes", "text": "Любит кофе"}
    ]
    assert stat.S_IMODE(memory.path.stat().st_mode) == 0o600


def test_replace_keeps_section(tmp_path: Path) -> None:
    memory = tool(tmp_path)
    result = memory.write("replace", "Любит зелёный чай", "user", 2)
    assert result["entries"][1] == {
        "id": 2,
        "section": "notes",
        "text": "Любит зелёный чай",
    }


def test_remove(tmp_path: Path) -> None:
    memory = tool(tmp_path)
    result = memory.write("remove", None, "user", 1)
    assert result["entries"] == [{"id": 1, "section": "notes", "text": "Любит чай"}]
    assert "Павел" not in memory.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("entry_id", [None, 7])
def test_unknown_id(tmp_path: Path, entry_id: int | None) -> None:
    memory = tool(tmp_path)
    with pytest.raises(ToolError, match="сначала прочитай память"):
        memory.write("remove", None, "user", entry_id)
    with pytest.raises(ToolError, match="сначала прочитай память"):
        memory.write("replace", "x", "user", entry_id)
    assert memory.path.read_text(encoding="utf-8") == FILE


@pytest.mark.parametrize("text", [None, "", "   "])
def test_empty_text(tmp_path: Path, text: str | None) -> None:
    memory = tool(tmp_path)
    with pytest.raises(ToolError, match="Пустой текст"):
        memory.write("add", text, "user", None)
    with pytest.raises(ToolError, match="Пустой текст"):
        memory.write("replace", text, "user", 1)


def test_bad_section_and_op(tmp_path: Path) -> None:
    memory = tool(tmp_path)
    with pytest.raises(ToolError):
        memory.write("add", "x", "other", None)
    with pytest.raises(ToolError):
        memory.write("clear", None, "user", None)
    assert memory.path.read_text(encoding="utf-8") == FILE


def test_add_over_limit(tmp_path: Path) -> None:
    limit = len(FILE.rstrip("\n")) + 5
    memory = tool(tmp_path, max_chars=limit)
    before = memory.path.read_bytes()
    with pytest.raises(ToolError, match=f"не хватает 10 символов из {limit}"):
        memory.write("add", "Двенадцать!!", "user", None)
    assert memory.path.read_bytes() == before


def test_remove_over_limit(tmp_path: Path) -> None:
    memory = tool(tmp_path, max_chars=10)
    result = memory.write("remove", None, "user", 2)
    assert result["entries"] == [{"id": 1, "section": "user", "text": "Зовут Павел"}]


def test_read_error(tmp_path: Path) -> None:
    path = tmp_path / "memory.md"
    path.write_bytes(b"\xff\xfe")
    memory = MemoryTool(path, 2200)
    with pytest.raises(ToolError, match="не читается"):
        memory.read()
    with pytest.raises(ToolError, match="не читается"):
        memory.write("add", "x", "user", None)


def test_write_error(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    memory = MemoryTool(locked / "memory.md", 2200)
    try:
        with pytest.raises(ToolError, match="не записана"):
            memory.write("add", "x", "user", None)
    finally:
        locked.chmod(0o700)
