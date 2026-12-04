from typing import Any

from voca.delegation.ports import Step
from voca.delegation.sse import (
    PREVIEW_LIMIT,
    Frames,
    now_of,
    step_of,
    step_view,
)


def feed_all(lines: list[str]) -> list[dict[str, Any]]:
    frames = Frames()
    events: list[dict[str, Any]] = []
    for line in lines:
        event = frames.feed(line)
        if event is not None:
            events.append(event)
    return events


def step(
    seq: int,
    kind: str,
    tool: str | None = None,
    preview: str = "",
    error: bool | None = None,
    at: float = 0.0,
) -> Step:
    return Step(seq, kind, tool, preview, error, at)


def test_frames_skip_comments_and_fields() -> None:
    lines = [": open", "", ": keepalive", "", ": stream closed", ""]
    lines += ["id: 3", "event: x", "", "retry: 10", ""]
    assert feed_all(lines) == []


def test_frames_event_and_multiline_data() -> None:
    lines = [
        "id: 0",
        'data: {"event": "tool.started", "seq": 0}',
        "",
        'data: {"event": "tool.completed",',
        'data:"seq": 1}',
        "",
    ]
    assert feed_all(lines) == [
        {"event": "tool.started", "seq": 0},
        {"event": "tool.completed", "seq": 1},
    ]


def test_frames_bad_json_skipped() -> None:
    lines = ["data: {not json", "", "data: [1, 2]", "", 'data: {"seq": 2}', ""]
    assert feed_all(lines) == [{"seq": 2}]


def test_frames_replay_truncated_has_no_seq() -> None:
    lines = ['data: {"event": "replay.truncated", "oldest_seq": 4}', ""]
    events = feed_all(lines)
    assert events == [{"event": "replay.truncated", "oldest_seq": 4}]
    assert "seq" not in events[0]


def test_step_of_kinds() -> None:
    base = {"seq": 1, "timestamp": 5.0}
    started = step_of(
        {**base, "event": "tool.started", "tool": "terminal", "preview": "ls"}, 9.0
    )
    assert started == Step(1, "tool.started", "terminal", "ls", None, 5.0)
    completed = step_of(
        {**base, "event": "tool.completed", "tool": "terminal", "error": True}, 9.0
    )
    assert completed == Step(1, "tool.completed", "terminal", "", True, 5.0)
    ok = step_of({**base, "event": "tool.completed", "error": "yes"}, 9.0)
    assert ok is not None and ok.error is False
    reasoning = step_of(
        {**base, "event": "reasoning.available", "text": "думаю", "preview": "x"}, 9.0
    )
    assert reasoning == Step(1, "reasoning.available", None, "думаю", None, 5.0)
    start = step_of({**base, "event": "subagent.start", "goal": "цель"}, 9.0)
    assert start is not None and start.preview == "цель"
    start = step_of(
        {**base, "event": "subagent.start", "preview": "п", "goal": "цель"}, 9.0
    )
    assert start is not None and start.preview == "п"
    complete = step_of({**base, "event": "subagent.complete", "summary": "итог"}, 9.0)
    assert complete is not None and complete.preview == "итог"
    complete = step_of(
        {**base, "event": "subagent.complete", "preview": "п", "summary": "итог"}, 9.0
    )
    assert complete is not None and complete.preview == "п"
    assert step_of({**base, "event": "message.delta", "delta": "x"}, 9.0) is None
    assert step_of({**base, "event": "run.completed"}, 9.0) is None
    assert step_of({"event": "replay.truncated"}, 9.0) is None
    assert step_of({"event": "tool.started", "seq": True}, 9.0) is None
    assert step_of({"event": "tool.started", "seq": "1"}, 9.0) is None


def test_step_of_clips_preview() -> None:
    text = "  " + "я" * (PREVIEW_LIMIT + 50) + "  "
    result = step_of({"event": "tool.started", "seq": 0, "preview": text}, 0.0)
    assert result is not None and result.preview == "я" * PREVIEW_LIMIT
    result = step_of({"event": "tool.started", "seq": 0, "preview": 5}, 0.0)
    assert result is not None and result.preview == ""


def test_step_of_time_fallback() -> None:
    result = step_of({"event": "tool.started", "seq": 0}, 7.5)
    assert result is not None and result.at == 7.5
    result = step_of({"event": "tool.started", "seq": 0, "timestamp": True}, 7.5)
    assert result is not None and result.at == 7.5
    result = step_of({"event": "tool.started", "seq": 0, "timestamp": 3}, 7.5)
    assert result is not None and result.at == 3.0


def test_now_of_skips_empty_completed() -> None:
    steps = [
        step(0, "tool.started", "read_file", "a.py"),
        step(1, "tool.completed", "read_file"),
    ]
    assert now_of(steps) == "read_file: a.py"
    steps.append(step(2, "tool.completed", "terminal", "ok"))
    assert now_of(steps) == "terminal: ok"


def test_now_of_labels() -> None:
    assert now_of([step(0, "tool.started", "terminal")]) == "terminal"
    assert now_of([step(0, "tool.started", None, "ls")]) == "инструмент: ls"
    assert now_of([step(0, "tool.started")]) == "инструмент"
    assert now_of([step(0, "subagent.start", None, "цель")]) == "подзадача: цель"
    assert now_of([step(0, "subagent.complete")]) == "подзадача"
    assert now_of([step(0, "reasoning.available", None, "мысль")]) == "думает"


def test_now_of_none_without_steps() -> None:
    assert now_of([]) is None
    assert now_of([step(0, "tool.completed", "terminal")]) is None


def test_step_view_omits_empty() -> None:
    assert step_view(step(0, "reasoning.available", at=4.0), 10.0) == {
        "kind": "reasoning.available",
        "ago_s": 6,
    }
    full = step(1, "tool.completed", "terminal", "ok", False, 12.0)
    assert step_view(full, 10.0) == {
        "kind": "tool.completed",
        "tool": "terminal",
        "preview": "ok",
        "error": False,
        "ago_s": 0,
    }
