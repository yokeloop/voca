from datetime import UTC, datetime
from typing import Any

EXT = "https://github.com/yokeloop/voca/blob/main/docs/a2a-control-v1.md"
RUNNING = frozenset({"started", "running", "stopping", "unknown"})
TERMINAL = frozenset({"completed", "failed", "interrupted", "cancelled"})
APPROVAL_FIELDS = ("request_id", "description", "command", "choices")
STEP_KINDS = (
    "tool.started",
    "tool.completed",
    "subagent.start",
    "subagent.complete",
    "reasoning.available",
)
STEP_FIELDS = (
    "seq",
    "event",
    "tool",
    "preview",
    "text",
    "goal",
    "summary",
    "error",
    "timestamp",
)


class BadRun(Exception):
    def __init__(self, status: object) -> None:
        super().__init__(f"status {status!r}")
        self.status = status


def approval_of(body: dict[str, Any]) -> dict[str, Any] | None:
    for control in body.get("pending_controls") or []:
        if isinstance(control, dict) and control.get("kind") == "approval":
            return {
                "kind": "approval",
                "request_id": control.get("prompt_id"),
                "execution_generation": control.get("execution_generation"),
                "description": control.get("description"),
                "command": control.get("command"),
                "choices": control.get("choices"),
            }
    approval = body.get("approval")
    if not isinstance(approval, dict):
        return None
    return {
        "kind": "approval",
        **{key: approval[key] for key in APPROVAL_FIELDS if key in approval},
    }


def clarify_of(body: dict[str, Any]) -> dict[str, Any] | None:
    for control in body.get("pending_controls") or []:
        if isinstance(control, dict) and control.get("kind") == "clarify":
            return {
                "kind": "clarify",
                "request_id": control.get("prompt_id"),
                "execution_generation": control.get("execution_generation"),
                "question": control.get("question"),
                "choices": control.get("choices") or [],
                "multi_select": bool(control.get("multi_select")),
            }
    return None


def context_of(body: dict[str, Any]) -> str:
    session_id = body.get("session_id")
    if isinstance(session_id, str):
        return session_id
    return str(body.get("run_id", ""))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def asking(run_id: str, context_id: str, data: dict[str, Any]) -> dict[str, Any]:
    if data["kind"] == "approval":
        text = f"{data.get('description')}: {data.get('command')}"
    else:
        text = str(data.get("question") or "")
    return {
        "messageId": f"{run_id}:{data.get('request_id')}",
        "role": "ROLE_AGENT",
        "taskId": run_id,
        "contextId": context_id,
        "parts": [{"text": text}, {"data": data}],
        "metadata": {EXT: data},
        "extensions": [EXT],
    }


def said(run_id: str, text: str) -> dict[str, Any]:
    return {
        "messageId": f"{run_id}:status",
        "role": "ROLE_AGENT",
        "parts": [{"text": text}],
    }


def task_of(body: dict[str, Any], context_id: str) -> dict[str, Any]:
    run_id = str(body.get("run_id", ""))
    status = body.get("status")
    task: dict[str, Any] = {"id": run_id, "contextId": context_id}
    message: dict[str, Any] | None = None
    if status == "queued":
        state = "TASK_STATE_SUBMITTED"
    elif status in RUNNING:
        state = "TASK_STATE_WORKING"
        clarify = clarify_of(body) if status != "unknown" else None
        if clarify is not None:
            state = "TASK_STATE_INPUT_REQUIRED"
            message = asking(run_id, context_id, clarify)
    elif status == "waiting_for_approval":
        state = "TASK_STATE_WORKING"
        approval = approval_of(body)
        if approval is not None:
            state = "TASK_STATE_INPUT_REQUIRED"
            message = asking(run_id, context_id, approval)
    elif status == "completed":
        state = "TASK_STATE_COMPLETED"
        output = body.get("output") or ""
        task["artifacts"] = [{"artifactId": "output", "parts": [{"text": output}]}]
    elif status in ("failed", "interrupted"):
        state = "TASK_STATE_FAILED"
        message = said(run_id, str(body["error"]) if body.get("error") else status)
    elif status == "cancelled":
        state = "TASK_STATE_CANCELED"
        message = said(run_id, "cancelled")
    else:
        raise BadRun(status)
    task["status"] = {"state": state, "timestamp": now()}
    if message is not None:
        task["status"]["message"] = message
    return task


def step_of(event: dict[str, Any]) -> dict[str, Any] | None:
    seq = event.get("seq")
    if event.get("event") not in STEP_KINDS:
        return None
    if not isinstance(seq, int) or isinstance(seq, bool):
        return None
    return {key: event[key] for key in STEP_FIELDS if key in event}
