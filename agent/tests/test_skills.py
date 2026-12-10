from pathlib import Path

import pytest
from livekit.agents import ToolError

from voca.conversation.skills import (
    HEADER,
    Catalog,
    SkillFormatError,
    SkillLimits,
    collect,
    listing,
    parse,
    skipped_rows,
)
from voca.tools.skills import SkillsTool

LIMITS = SkillLimits()


def skill_text(name: str, description: str = "Описание.", body: str = "Тело.") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}\n"


def write_skill(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_accepts_example() -> None:
    assert parse(skill_text("alpha", "Описание альфа.", "Шаг один.\nШаг два.")) == (
        "alpha",
        "Описание альфа.",
        "Шаг один.\nШаг два.",
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("name: alpha\ndescription: x\n---\nТело.", "нет frontmatter"),
        ("---\ndescription: x\n---\nТело.", "нет name"),
        ("---\nname: \ndescription: x\n---\nТело.", "нет name"),
        ("---\nname: alpha\n---\nТело.", "нет description"),
        ("---\nname: alpha\ndescription:   \n---\nТело.", "нет description"),
        (
            "---\nname: alpha\ndescription: x\n  ещё строка\n---\nТело.",
            "нет frontmatter",
        ),
        ("---\nname: alpha\ndescription: x\n---\n  \n", "пустое тело"),
        ("---\nname: alpha\ndescription: x\n---", "пустое тело"),
    ],
)
def test_parse_rejects(text: str, reason: str) -> None:
    with pytest.raises(SkillFormatError, match=reason):
        parse(text)


def test_collect_order(tmp_path: Path) -> None:
    write_skill(tmp_path / "beta", skill_text("beta"))
    write_skill(tmp_path / "alpha", skill_text("alpha"))
    write_skill(tmp_path / "agent" / "zeta", skill_text("zeta"))
    write_skill(tmp_path / "agent" / "aardvark", skill_text("aardvark"))
    catalog = collect(tmp_path, LIMITS)
    assert [(s.name, s.owner) for s in catalog.listed] == [
        ("alpha", "system"),
        ("beta", "system"),
        ("aardvark", "agent"),
        ("zeta", "agent"),
    ]
    assert catalog.skipped == ()
    assert catalog.listed[0].body == "Тело."
    assert catalog.listed[0].path == tmp_path / "alpha" / "SKILL.md"


def test_system_wins_name_clash(tmp_path: Path) -> None:
    write_skill(tmp_path / "alpha", skill_text("alpha", "Системный."))
    agent = write_skill(tmp_path / "agent" / "alpha", skill_text("alpha", "Агента."))
    catalog = collect(tmp_path, LIMITS)
    assert [(s.name, s.description) for s in catalog.listed] == [
        ("alpha", "Системный.")
    ]
    assert [(s.path, s.reason) for s in catalog.skipped] == [
        (str(agent.absolute()), "имя занято системным")
    ]


def test_agent_name_taken(tmp_path: Path) -> None:
    path = write_skill(tmp_path / "agent" / "agent", skill_text("agent"))
    catalog = collect(tmp_path, LIMITS)
    assert catalog.listed == ()
    assert [(s.path, s.reason) for s in catalog.skipped] == [
        (str(path.absolute()), "имя agent занято")
    ]


def test_broken_skills_skipped(tmp_path: Path) -> None:
    limits = SkillLimits(max_description_chars=10, max_body_chars=10)
    write_skill(tmp_path / "good", skill_text("good"))
    write_skill(tmp_path / "Morning", skill_text("Morning"))
    write_skill(tmp_path / "a", skill_text("a"))
    write_skill(tmp_path / "other", skill_text("another"))
    write_skill(tmp_path / "long-desc", skill_text("long-desc", "д" * 11))
    write_skill(tmp_path / "long-body", skill_text("long-body", body="т" * 11))
    folder = tmp_path / "binary"
    folder.mkdir()
    (folder / "SKILL.md").write_bytes(b"\xff\xfe")
    empty = tmp_path / "empty"
    empty.mkdir()
    write_skill(tmp_path / "agent" / "plain", "без frontmatter")
    catalog = collect(tmp_path, limits)
    assert [s.name for s in catalog.listed] == ["good"]
    assert [(s.path, s.reason) for s in catalog.skipped] == [
        (str((tmp_path / "Morning" / "SKILL.md").absolute()), "неверное имя"),
        (str((tmp_path / "a" / "SKILL.md").absolute()), "неверное имя"),
        (str((tmp_path / "binary" / "SKILL.md").absolute()), "не UTF-8"),
        (str(empty.absolute()), "нет SKILL.md"),
        (str((tmp_path / "long-body" / "SKILL.md").absolute()), "тело длиннее 10"),
        (str((tmp_path / "long-desc" / "SKILL.md").absolute()), "описание длиннее 10"),
        (
            str((tmp_path / "other" / "SKILL.md").absolute()),
            "имя не совпадает с папкой",
        ),
        (
            str((tmp_path / "agent" / "plain" / "SKILL.md").absolute()),
            "нет frontmatter",
        ),
    ]


def test_max_listed(tmp_path: Path) -> None:
    for name in ("alpha", "beta"):
        write_skill(tmp_path / name, skill_text(name))
    write_skill(tmp_path / "agent" / "gamma", skill_text("gamma"))
    catalog = collect(tmp_path, SkillLimits(max_listed=2))
    assert [s.name for s in catalog.listed] == ["alpha", "beta"]
    assert [(s.path, s.reason) for s in catalog.skipped] == [
        (
            str((tmp_path / "agent" / "gamma" / "SKILL.md").absolute()),
            "сверх max_listed",
        )
    ]


def test_top_level_file_ignored(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("заметка", encoding="utf-8")
    assert collect(tmp_path, LIMITS) == Catalog((), ())


def test_missing_directory(tmp_path: Path) -> None:
    assert collect(tmp_path / "skills", LIMITS) == Catalog((), ())
    (tmp_path / "skills").write_text("файл", encoding="utf-8")
    assert collect(tmp_path / "skills", LIMITS) == Catalog((), ())


def test_listing(tmp_path: Path) -> None:
    assert listing(()) == ""
    write_skill(tmp_path / "alpha", skill_text("alpha", "Описание альфа."))
    write_skill(tmp_path / "beta", skill_text("beta", "Описание бета."))
    assert listing(collect(tmp_path, LIMITS).listed) == (
        f"{HEADER}\nalpha — Описание альфа.\nbeta — Описание бета."
    )


def test_skipped_rows(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert skipped_rows(collect(tmp_path, LIMITS).skipped) == [
        {"path": str(empty.absolute()), "reason": "нет SKILL.md"}
    ]


def test_tool_reads_listed(tmp_path: Path) -> None:
    write_skill(tmp_path / "alpha", skill_text("alpha", "Описание альфа.", "Шаг."))
    assert SkillsTool(tmp_path, LIMITS).read("alpha") == {
        "name": "alpha",
        "description": "Описание альфа.",
        "body": "Шаг.",
    }


def test_tool_refuses_unlisted(tmp_path: Path) -> None:
    write_skill(tmp_path / "alpha", skill_text("alpha"))
    write_skill(tmp_path / "beta", skill_text("beta"))
    write_skill(tmp_path / "broken", "без frontmatter")
    tool = SkillsTool(tmp_path, SkillLimits(max_listed=1))
    for name in ("missing", "broken", "beta"):
        with pytest.raises(ToolError, match=f"Скилла {name} нет в перечне"):
            tool.read(name)


def test_tool_reads_fresh_body(tmp_path: Path) -> None:
    write_skill(tmp_path / "alpha", skill_text("alpha", body="Старое."))
    tool = SkillsTool(tmp_path, LIMITS)
    assert tool.read("alpha")["body"] == "Старое."
    write_skill(tmp_path / "alpha", skill_text("alpha", body="Новое."))
    assert tool.read("alpha")["body"] == "Новое."
