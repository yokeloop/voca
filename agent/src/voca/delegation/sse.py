import json
from collections.abc import Sequence
from typing import Any

from voca.delegation.ports import Step

STEPS_KEPT = 20
PREVIEW_LIMIT = 200
STEP_KINDS = (
    "tool.started",
    "tool.completed",
    "subagent.start",
    "subagent.complete",
    "reasoning.available",
)
PREVIEW_FIELDS = {
    "tool.started": ("preview",),
    "tool.completed": ("preview",),
    "reasoning.available": ("text",),
    "subagent.start": ("preview", "goal"),
    "subagent.complete": ("preview", "summary"),
}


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


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def preview_of(event: dict[str, Any], kind: str) -> str:
    for field in PREVIEW_FIELDS[kind]:
        value = event.get(field)
        if isinstance(value, str) and value:
            return value.strip()[:PREVIEW_LIMIT]
    return ""


def step_of(event: dict[str, Any], now: float) -> Step | None:
    kind = event.get("event")
    seq = event.get("seq")
    if kind not in STEP_KINDS or not isinstance(seq, int) or isinstance(seq, bool):
        return None
    tool = event.get("tool")
    timestamp = event.get("timestamp")
    return Step(
        seq=seq,
        kind=kind,
        tool=tool if isinstance(tool, str) else None,
        preview=preview_of(event, kind),
        error=event.get("error") is True if kind == "tool.completed" else None,
        at=float(timestamp) if is_number(timestamp) else now,
    )


def now_of(steps: Sequence[Step]) -> str | None:
    for step in reversed(steps):
        if step.kind == "tool.completed" and not step.preview:
            continue
        if step.kind == "reasoning.available":
            return "думает"
        name = (
            (step.tool or "инструмент")
            if step.kind.startswith("tool.")
            else "подзадача"
        )
        return f"{name}: {step.preview}" if step.preview else name
    return None


def step_view(step: Step, now: float) -> dict[str, Any]:
    view: dict[str, Any] = {"kind": step.kind}
    if step.tool is not None:
        view["tool"] = step.tool
    if step.preview:
        view["preview"] = step.preview
    if step.error is not None:
        view["error"] = step.error
    view["ago_s"] = max(0, round(now - step.at))
    return view
