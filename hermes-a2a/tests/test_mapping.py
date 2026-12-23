from typing import Any

import pytest

from hermes_a2a.mapping import (
    EXT,
    BadRun,
    approval_of,
    clarify_of,
    context_of,
    step_of,
    task_of,
)

APPROVAL = {
    "kind": "approval",
    "prompt_id": "p1",
    "execution_generation": 1,
    "command": "rm -r x",
    "description": "recursive delete",
    "choices": ["once", "session", "always", "deny"],
}
CLARIFY = {
    "kind": "clarify",
    "prompt_id": "q1",
    "execution_generation": 2,
    "question": 'Какой цвет?\nReply "skip" to skip',
    "choices": ["A (Recommended)", "B"],
    "multi_select": False,
}


def run(status: str, **fields: Any) -> dict[str, Any]:
    return {"run_id": "r1", "session_id": "s1", "status": status, **fields}


def state(task: dict[str, Any]) -> str:
    value: str = task["status"]["state"]
    return value


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("queued", "TASK_STATE_SUBMITTED"),
        ("started", "TASK_STATE_WORKING"),
        ("running", "TASK_STATE_WORKING"),
        ("stopping", "TASK_STATE_WORKING"),
        ("unknown", "TASK_STATE_WORKING"),
    ],
)
def test_plain_states(status: str, expected: str) -> None:
    task = task_of(run(status), "s1")
    assert task["id"] == "r1"
    assert task["contextId"] == "s1"
    assert state(task) == expected
    assert "message" not in task["status"]
    assert "artifacts" not in task
    assert task["status"]["timestamp"].endswith("Z")


@pytest.mark.parametrize("status", ["started", "running", "stopping"])
def test_clarify_input_required(status: str) -> None:
    task = task_of(run(status, pending_controls=[CLARIFY]), "s1")
    assert state(task) == "TASK_STATE_INPUT_REQUIRED"
    message = task["status"]["message"]
    data = {
        "kind": "clarify",
        "request_id": "q1",
        "execution_generation": 2,
        "question": 'Какой цвет?\nReply "skip" to skip',
        "choices": ["A (Recommended)", "B"],
        "multi_select": False,
    }
    assert message == {
        "messageId": "r1:q1",
        "role": "ROLE_AGENT",
        "taskId": "r1",
        "contextId": "s1",
        "parts": [{"text": 'Какой цвет?\nReply "skip" to skip'}, {"data": data}],
        "metadata": {EXT: data},
        "extensions": [EXT],
    }


def test_approval_input_required() -> None:
    task = task_of(run("waiting_for_approval", pending_controls=[APPROVAL]), "s1")
    assert state(task) == "TASK_STATE_INPUT_REQUIRED"
    data = {
        "kind": "approval",
        "request_id": "p1",
        "execution_generation": 1,
        "description": "recursive delete",
        "command": "rm -r x",
        "choices": ["once", "session", "always", "deny"],
    }
    message = task["status"]["message"]
    assert message["messageId"] == "r1:p1"
    assert message["parts"] == [{"text": "recursive delete: rm -r x"}, {"data": data}]
    assert message["metadata"] == {EXT: data}
    assert message["extensions"] == [EXT]


def test_approval_wins_over_clarify() -> None:
    task = task_of(
        run("waiting_for_approval", pending_controls=[CLARIFY, APPROVAL]), "s1"
    )
    assert task["status"]["message"]["metadata"][EXT]["kind"] == "approval"


def test_legacy_approval_without_generation() -> None:
    body = run(
        "waiting_for_approval",
        approval={
            "request_id": "old",
            "description": "rm",
            "command": "rm x",
            "choices": ["once", "deny"],
        },
    )
    assert approval_of(body) == {
        "kind": "approval",
        "request_id": "old",
        "description": "rm",
        "command": "rm x",
        "choices": ["once", "deny"],
    }
    task = task_of(body, "s1")
    assert task["status"]["message"]["parts"][1]["data"] == approval_of(body)


def test_clarify_passes_raw() -> None:
    clarify = clarify_of(run("running", pending_controls=[CLARIFY]))
    assert clarify is not None
    assert clarify["question"] == 'Какой цвет?\nReply "skip" to skip'
    assert clarify["choices"] == ["A (Recommended)", "B"]
    assert clarify_of(run("running")) is None
    assert approval_of(run("running")) is None


def test_completed() -> None:
    task = task_of(run("completed", output="готово"), "s1")
    assert state(task) == "TASK_STATE_COMPLETED"
    assert task["artifacts"] == [
        {"artifactId": "output", "parts": [{"text": "готово"}]}
    ]
    empty = task_of(run("completed", output=None), "s1")
    assert empty["artifacts"][0]["parts"] == [{"text": ""}]


@pytest.mark.parametrize(
    ("status", "fields", "text"),
    [
        ("failed", {"error": "boom"}, "boom"),
        ("failed", {}, "failed"),
        ("interrupted", {"error": None}, "interrupted"),
        ("interrupted", {"error": {"code": "x"}}, "{'code': 'x'}"),
    ],
)
def test_failed(status: str, fields: dict[str, Any], text: str) -> None:
    task = task_of(run(status, **fields), "s1")
    assert state(task) == "TASK_STATE_FAILED"
    assert task["status"]["message"] == {
        "messageId": "r1:status",
        "role": "ROLE_AGENT",
        "parts": [{"text": text}],
    }


def test_cancelled() -> None:
    task = task_of(run("cancelled"), "s1")
    assert state(task) == "TASK_STATE_CANCELED"
    assert task["status"]["message"]["parts"] == [{"text": "cancelled"}]


def test_bad_run() -> None:
    with pytest.raises(BadRun):
        task_of(run("exploded"), "s1")


def test_context_of() -> None:
    assert context_of(run("running")) == "s1"
    assert context_of({"run_id": "r2", "session_id": None}) == "r2"


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (
            {"event": "tool.started", "seq": 1, "tool": "terminal", "preview": "ls"},
            {"seq": 1, "event": "tool.started", "tool": "terminal", "preview": "ls"},
        ),
        (
            {"event": "tool.completed", "seq": 2, "error": True, "run_id": "r1"},
            {"seq": 2, "event": "tool.completed", "error": True},
        ),
        (
            {"event": "subagent.start", "seq": 3, "goal": "g", "timestamp": 1.5},
            {"seq": 3, "event": "subagent.start", "goal": "g", "timestamp": 1.5},
        ),
        (
            {"event": "subagent.complete", "seq": 4, "summary": "s"},
            {"seq": 4, "event": "subagent.complete", "summary": "s"},
        ),
        (
            {"event": "reasoning.available", "seq": 5, "text": "думаю"},
            {"seq": 5, "event": "reasoning.available", "text": "думаю"},
        ),
        ({"event": "run.completed", "seq": 6}, None),
        ({"event": "tool.started", "tool": "terminal"}, None),
        ({"event": "tool.started", "seq": True}, None),
    ],
)
def test_step_of(event: dict[str, Any], expected: dict[str, Any] | None) -> None:
    assert step_of(event) == expected
