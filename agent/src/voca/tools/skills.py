from pathlib import Path
from typing import Any

from livekit.agents import ToolError

from voca.conversation.skills import SkillLimits, collect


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
