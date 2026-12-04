CREATE TABLE tasks_new (
  tool_call_id TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'waiting_approval', 'waiting_answer', 'unknown', 'succeeded', 'failed')),
  run_id TEXT,
  result TEXT,
  error TEXT,
  created_at REAL NOT NULL,
  delivered_at REAL,
  stop_requested_at REAL,
  approval TEXT,
  stop_reason TEXT CHECK (stop_reason IN ('user', 'timeout')),
  input TEXT,
  question TEXT
) STRICT;

INSERT INTO tasks_new (tool_call_id, text, status, run_id, result, error, created_at,
                       delivered_at, stop_requested_at, approval, stop_reason, input)
SELECT tool_call_id, text, status, run_id, result, error, created_at,
       delivered_at, stop_requested_at, approval, stop_reason, input
FROM tasks;

DROP TABLE tasks;
ALTER TABLE tasks_new RENAME TO tasks;
CREATE INDEX tasks_open ON tasks(created_at) WHERE status IN ('queued', 'running', 'waiting_approval', 'waiting_answer', 'unknown');

CREATE TABLE events_new (
  id INTEGER PRIMARY KEY,
  tool_call_id TEXT NOT NULL REFERENCES tasks(tool_call_id),
  kind TEXT NOT NULL CHECK (kind IN ('approval', 'question', 'result', 'failure')),
  request_id TEXT NOT NULL DEFAULT '',
  danger TEXT CHECK (danger IN ('low', 'medium', 'high')),
  state TEXT NOT NULL CHECK (state IN ('arrived', 'mentioned', 'essence', 'closed')),
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  closed_reason TEXT,
  UNIQUE (tool_call_id, kind, request_id)
) STRICT;

INSERT INTO events_new (id, tool_call_id, kind, request_id, danger, state,
                        created_at, updated_at, closed_reason)
SELECT id, tool_call_id, kind, request_id, danger, state,
       created_at, updated_at, closed_reason
FROM events;

DROP TABLE events;
ALTER TABLE events_new RENAME TO events;
CREATE INDEX events_open ON events(created_at) WHERE state != 'closed';
