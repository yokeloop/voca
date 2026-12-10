import hashlib
import shutil
from pathlib import Path
from typing import Any

from livekit.agents import ToolError

from voca.conversation.memory_keeper import write_atomic
from voca.conversation.skills import (
    AGENT_DIR,
    SKILL_FILE,
    SkillLimits,
    collect,
    folders,
)


class SkillChanged(Exception):
    pass


class SkillTaken(Exception):
    pass


class SkillsTool:
    def __init__(self, directory: Path, limits: SkillLimits) -> None:
        self.directory = directory
        self.limits = limits

    def read(self, name: str) -> dict[str, Any]:
        for skill in collect(self.directory, self.limits).listed:
            if skill.name == name:
                return {
                    "name": skill.name,
                    "description": skill.description,
                    "body": skill.body,
                }
        raise ToolError(f"Скилла {name} нет в перечне: назови имя из перечня скиллов.")

    def is_system(self, name: str) -> bool:
        return name != AGENT_DIR and (self.directory / name).is_dir()

    def agent_file(self, name: str) -> Path:
        return self.directory / AGENT_DIR / name / SKILL_FILE

    def taken(self) -> list[str]:
        return sorted(
            folder.name
            for folder in [
                *folders(self.directory, AGENT_DIR),
                *folders(self.directory / AGENT_DIR, None),
            ]
        )

    def current(self, name: str) -> tuple[str, str]:
        data = self.agent_file(name).read_bytes()
        return data.decode("utf-8"), hashlib.sha256(data).hexdigest()

    def write(self, name: str, text: str, expected_sha: str | None) -> None:
        if expected_sha is None:
            if self.is_system(name) or self.agent_file(name).parent.exists():
                raise SkillTaken(name)
        else:
            try:
                _, sha = self.current(name)
            except (OSError, UnicodeDecodeError) as error:
                raise SkillChanged(name) from error
            if sha != expected_sha:
                raise SkillChanged(name)
        write_atomic(self.agent_file(name), text)

    def remove(self, name: str) -> None:
        shutil.rmtree(self.directory / AGENT_DIR / name)
