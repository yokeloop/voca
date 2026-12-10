import hashlib
from pathlib import Path

import pytest

from voca.conversation.instructions import InstructionError, InstructionLoader

EXAMPLE = Path(__file__).resolve().parents[2] / "instructions.example"


def write_set(directory: Path) -> None:
    (directory / "SOUL.md").write_text("Душа.\n", encoding="utf-8")
    (directory / "user.md").write_text("  Пользователь.  ", encoding="utf-8")
    (directory / "agent.md").write_text("Агент.", encoding="utf-8")


def test_first_failure_raises(tmp_path: Path) -> None:
    with pytest.raises(InstructionError, match="SOUL.md"):
        InstructionLoader(tmp_path).load()


def test_fresh_set(tmp_path: Path) -> None:
    write_set(tmp_path)
    loaded = InstructionLoader(tmp_path).load()
    assert loaded.source == "fresh"
    assert loaded.error is None
    assert loaded.text == "Душа.\n\nПользователь.\n\nАгент."
    assert loaded.sha256 == hashlib.sha256(loaded.text.encode()).hexdigest()


def test_late_failure_gives_last_valid(tmp_path: Path) -> None:
    write_set(tmp_path)
    loader = InstructionLoader(tmp_path)
    first = loader.load()
    (tmp_path / "user.md").unlink()
    missing = loader.load()
    assert missing.source == "last_valid"
    assert missing.sha256 == first.sha256
    assert missing.text == first.text
    assert missing.error is not None and "user.md" in missing.error
    (tmp_path / "user.md").write_text("   \n", encoding="utf-8")
    empty = loader.load()
    assert empty.source == "last_valid"
    assert empty.error is not None and "пустой" in empty.error
    (tmp_path / "user.md").write_bytes(b"\xff")
    binary = loader.load()
    assert binary.source == "last_valid"
    assert binary.error is not None and "не UTF-8" in binary.error
    assert loader.last == first


def test_fix_returns_fresh(tmp_path: Path) -> None:
    write_set(tmp_path)
    loader = InstructionLoader(tmp_path)
    first = loader.load()
    (tmp_path / "user.md").unlink()
    assert loader.load().source == "last_valid"
    (tmp_path / "user.md").write_text("Другой пользователь.", encoding="utf-8")
    fixed = loader.load()
    assert fixed.source == "fresh"
    assert fixed.error is None
    assert fixed.sha256 != first.sha256


def test_example_set_is_valid() -> None:
    loaded = InstructionLoader(EXAMPLE).load()
    assert loaded.source == "fresh"
    assert loaded.skipped == ()
    assert "morning-brief — " in loaded.text


def test_example_names_skill_rules() -> None:
    text = (EXAMPLE / "agent.md").read_text(encoding="utf-8")
    assert "skill_read" in text
    assert "без вызова инструмента" in text
    assert "тремя вызовами" in text


def test_example_names_skill_write_rules() -> None:
    text = (EXAMPLE / "agent.md").read_text(encoding="utf-8")
    assert "skill_write" in text
    assert "не говори, что скилл готов" in text
    assert "Системные скиллы не меняй" in text


def test_example_retells_substance() -> None:
    text = (EXAMPLE / "agent.md").read_text(encoding="utf-8")
    assert "числа, имена, выводы" in text
    assert "как есть" in text
    assert "не зачитывай результат целиком" not in text


def write_skill(
    directory: Path, name: str, description: str, body: str = "Тело."
) -> Path:
    folder = directory / name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(
        f"---\nname: {name.rsplit('/', 1)[-1]}\ndescription: {description}\n---\n{body}\n",
        encoding="utf-8",
    )
    return path


def test_skills_listed_after_agent(tmp_path: Path) -> None:
    write_set(tmp_path)
    write_skill(tmp_path / "skills", "alpha", "Описание альфа.")
    loaded = InstructionLoader(tmp_path).load()
    assert loaded.text == (
        "Душа.\n\nПользователь.\n\nАгент.\n\n"
        "[СКИЛЛЫ — тело по skill_read]\nalpha — Описание альфа."
    )
    assert loaded.skipped == ()


def test_skills_change_sha(tmp_path: Path) -> None:
    write_set(tmp_path)
    skills = tmp_path / "skills"
    write_skill(skills, "alpha", "Описание альфа.")
    loader = InstructionLoader(tmp_path)
    first = loader.load().sha256
    beta = write_skill(skills, "beta", "Описание бета.")
    added = loader.load().sha256
    assert added != first
    write_skill(skills, "beta", "Другое описание.")
    edited = loader.load().sha256
    assert edited not in (first, added)
    write_skill(skills, "beta", "Другое описание.", "Другое тело.")
    assert loader.load().sha256 == edited
    beta.unlink()
    beta.parent.rmdir()
    assert loader.load().sha256 == first


def test_broken_skill_skipped(tmp_path: Path) -> None:
    write_set(tmp_path)
    skills = tmp_path / "skills"
    write_skill(skills, "alpha", "Описание альфа.")
    (skills / "plain").mkdir()
    (skills / "plain" / "SKILL.md").write_text("без frontmatter", encoding="utf-8")
    write_skill(skills, "Bad", "Описание.")
    write_skill(skills, "long", "д" * 201)
    loaded = InstructionLoader(tmp_path).load()
    assert loaded.source == "fresh"
    assert "alpha — Описание альфа." in loaded.text
    assert sorted(s.reason for s in loaded.skipped) == [
        "неверное имя",
        "нет frontmatter",
        "описание длиннее 200",
    ]


def test_system_skill_wins(tmp_path: Path) -> None:
    write_set(tmp_path)
    write_skill(tmp_path / "skills", "alpha", "Системный.")
    write_skill(tmp_path / "skills", "agent/alpha", "Агента.")
    loaded = InstructionLoader(tmp_path).load()
    assert "alpha — Системный." in loaded.text
    assert "Агента." not in loaded.text


def test_last_valid_keeps_skipped(tmp_path: Path) -> None:
    write_set(tmp_path)
    write_skill(tmp_path / "skills", "Bad", "Описание.")
    loader = InstructionLoader(tmp_path)
    first = loader.load()
    assert len(first.skipped) == 1
    (tmp_path / "user.md").unlink()
    missing = loader.load()
    assert missing.source == "last_valid"
    assert missing.text == first.text
    assert missing.skipped == first.skipped
