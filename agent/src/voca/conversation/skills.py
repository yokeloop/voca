import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

HEADER = "[СКИЛЛЫ — тело по skill_read]"
AGENT_DIR = "agent"
SKILL_FILE = "SKILL.md"
NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")


@dataclass(frozen=True)
class SkillLimits:
    max_description_chars: int = 200
    max_body_chars: int = 4000
    max_listed: int = 20


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    path: Path
    owner: Literal["system", "agent"]


@dataclass(frozen=True)
class Skipped:
    path: str
    reason: str


@dataclass(frozen=True)
class Catalog:
    listed: tuple[Skill, ...]
    skipped: tuple[Skipped, ...]


class SkillFormatError(Exception):
    pass


def field(line: str, key: str) -> str:
    prefix = f"{key}:"
    if not line.startswith(prefix):
        return ""
    return line[len(prefix) :].strip()


def parse(text: str) -> tuple[str, str, str]:
    lines = text.splitlines()
    padded = [*lines, "", "", "", ""]
    if padded[0] != "---":
        raise SkillFormatError("нет frontmatter")
    name = field(padded[1], "name")
    if not name:
        raise SkillFormatError("нет name")
    description = field(padded[2], "description")
    if not description:
        raise SkillFormatError("нет description")
    if padded[3] != "---":
        raise SkillFormatError("нет frontmatter")
    body = "\n".join(lines[4:]).strip()
    if not body:
        raise SkillFormatError("пустое тело")
    return name, description, body


def folders(directory: Path, exclude: str | None) -> list[Path]:
    try:
        if not directory.is_dir():
            return []
        return sorted(
            (p for p in directory.iterdir() if p.is_dir() and p.name != exclude),
            key=lambda p: p.name,
        )
    except OSError:
        return []


def read_skill(
    folder: Path, owner: Literal["system", "agent"], limits: SkillLimits
) -> Skill | Skipped:
    path = folder / SKILL_FILE
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError:
        return Skipped(str(folder.absolute()), "нет SKILL.md")
    except UnicodeDecodeError:
        return Skipped(str(path.absolute()), "не UTF-8")
    try:
        name, description, body = parse(text)
    except SkillFormatError as error:
        return Skipped(str(path.absolute()), str(error))
    if not NAME.fullmatch(name):
        return Skipped(str(path.absolute()), "неверное имя")
    if name == AGENT_DIR:
        return Skipped(str(path.absolute()), "имя agent занято")
    if name != folder.name:
        return Skipped(str(path.absolute()), "имя не совпадает с папкой")
    if len(description) > limits.max_description_chars:
        return Skipped(
            str(path.absolute()),
            f"описание длиннее {limits.max_description_chars}",
        )
    if len(body) > limits.max_body_chars:
        return Skipped(str(path.absolute()), f"тело длиннее {limits.max_body_chars}")
    return Skill(name, description, body, path, owner)


def collect(directory: Path, limits: SkillLimits) -> Catalog:
    listed: list[Skill] = []
    skipped: list[Skipped] = []
    system: set[str] = set()
    groups: list[tuple[Literal["system", "agent"], list[Path]]] = [
        ("system", folders(directory, AGENT_DIR)),
        ("agent", folders(directory / AGENT_DIR, None)),
    ]
    for owner, group in groups:
        for folder in group:
            found = read_skill(folder, owner, limits)
            if isinstance(found, Skipped):
                skipped.append(found)
                continue
            if owner == "agent" and found.name in system:
                skipped.append(
                    Skipped(str(found.path.absolute()), "имя занято системным")
                )
                continue
            if owner == "system":
                system.add(found.name)
            if len(listed) >= limits.max_listed:
                skipped.append(Skipped(str(found.path.absolute()), "сверх max_listed"))
                continue
            listed.append(found)
    return Catalog(tuple(listed), tuple(skipped))


def listing(listed: Sequence[Skill]) -> str:
    if not listed:
        return ""
    return HEADER + "\n" + "\n".join(f"{s.name} — {s.description}" for s in listed)


def skipped_rows(skipped: Sequence[Skipped]) -> list[dict[str, str]]:
    return [{"path": s.path, "reason": s.reason} for s in skipped]
