# VOCA control extension for A2A, v1

URI: `https://github.com/yokeloop/voca/blob/main/docs/a2a-control-v1.md`

This extension of A2A v1.0 carries what a long agent run needs beyond plain
text: approvals of dangerous commands, questions to the user, steering a
running task, stopping it and its steps. VOCA (`agent/src/voca/delegation/a2a.py`)
is the client; the bridge `hermes-a2a/` serves it over the Hermes Runs API.

## Declaration

An agent that supports the extension lists it in its Agent Card:

```json
"capabilities": {
  "streaming": true,
  "extensions": [
    {"uri": "https://github.com/yokeloop/voca/blob/main/docs/a2a-control-v1.md", "required": false}
  ]
}
```

The extension is never required: a client without it still works (see
«Without the extension»).

## Activation

The client names the extension in the `A2A-Extensions` header of every request
and in `message.extensions` of the messages that carry its parts:

```
A2A-Extensions: https://github.com/yokeloop/voca/blob/main/docs/a2a-control-v1.md
```

Below `URI` stands for the extension URI.

## Approval

When the run waits for an approval, the task is `TASK_STATE_INPUT_REQUIRED`
and `status.message` carries a `text` part (`<description>: <command>`), a
`data` part and the same object in `status.message.metadata[URI]`:

```json
{
  "kind": "approval",
  "request_id": "p1",
  "execution_generation": 1,
  "description": "recursive delete",
  "command": "rm -r /tmp/x",
  "choices": ["once", "session", "always", "deny"]
}
```

`execution_generation` is absent when the executor does not give one.

The answer is `SendMessage` with `message.taskId` and a `data` part:

```json
{"kind": "approval", "request_id": "p1", "choice": "once"}
```

## Clarify

A question of the run is `TASK_STATE_INPUT_REQUIRED` with a `text` part (the
question), a `data` part and the same object in `status.message.metadata[URI]`:

```json
{
  "kind": "clarify",
  "request_id": "q1",
  "execution_generation": 1,
  "question": "Which colour?",
  "choices": ["red", "blue"],
  "multi_select": false
}
```

The fields come as the executor sent them, without any cleanup; the client
decides how to show them.

The answer is `SendMessage` with `message.taskId` and a `data` part:

```json
{"kind": "clarify", "request_id": "q1", "answer": "blue"}
```

A plain `text` part sent while a question waits answers that question too.

## Steer

`SendMessage` with `message.taskId` and a `text` part, while the task is
`TASK_STATE_WORKING` (or `TASK_STATE_SUBMITTED`), adds the text to the running
work. Text sent to a terminal task is refused with `-32004`.

## Stop

`CancelTask`. The answer may come in a non-terminal state while the executor
winds down; the outcome is read with `GetTask`.

## Steps

`SubscribeToTask` sends the task first, then one `statusUpdate` per step of the
run, with `status.state` `TASK_STATE_WORKING` and the step in
`metadata[URI]`:

```json
{"seq": 3, "event": "tool.started", "tool": "terminal", "preview": "ls", "timestamp": 1766400000.5}
```

Keys: `seq` (integer, increasing) and `event` always; `tool`, `preview`,
`text`, `goal`, `summary`, `error` and `timestamp` when the executor gives
them. `event` is one of `tool.started`, `tool.completed`, `subagent.start`,
`subagent.complete`, `reasoning.available`.

When the run's event stream ends, the last `statusUpdate` carries the task's
current status without `metadata`, and the stream closes.

To continue after a break, the client sends the last seen `seq`:

```json
{"id": "<task id>", "metadata": {"URI": {"lastSeq": 2}}}
```

## Errors

| Code | Name | When |
| --- | --- | --- |
| `-32100` | ApprovalNotPending | no approval with this `request_id` waits |
| `-32101` | NotSteerable | no question with this `request_id` waits, the question is already answered, or the task neither works nor waits for an answer |
| `-32102` | UpstreamRejected | the executor refused the request; `data.status` and `data.code` name the refusal |

The extension also uses the standard A2A errors: `-32001` TaskNotFoundError,
`-32002` TaskNotCancelableError, `-32004` UnsupportedOperationError (text to a
terminal task, a stream of a terminal task), `-32009` VersionNotSupportedError.
The extension codes lie outside the A2A range `-32001…-32099`.

## Without the extension

An agent that does not support the extension sends `TASK_STATE_INPUT_REQUIRED`
without a `data` part: the client shows the text of `status.message` as a
question without choices and answers with a plain `text` part in a
`SendMessage` with `message.taskId`. Steering is a plain text message, stop is
`CancelTask`; there are no steps.
