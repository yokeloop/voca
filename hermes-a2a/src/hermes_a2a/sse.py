import json
from typing import Any


class Frames:
    def __init__(self) -> None:
        self.data: list[str] = []

    def feed(self, line: str) -> dict[str, Any] | None:
        if line == "":
            data, self.data = self.data, []
            if not data:
                return None
            try:
                event = json.loads("\n".join(data))
            except ValueError:
                return None
            return event if isinstance(event, dict) else None
        if line.startswith("data:"):
            value = line[len("data:") :]
            self.data.append(value.removeprefix(" "))
        return None
