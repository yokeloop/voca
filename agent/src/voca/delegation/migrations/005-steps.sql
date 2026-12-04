CREATE TABLE steps (
  tool_call_id TEXT NOT NULL REFERENCES tasks(tool_call_id),
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN (
    'tool.started', 'tool.completed', 'subagent.start',
    'subagent.complete', 'reasoning.available')),
  tool TEXT,
  preview TEXT NOT NULL DEFAULT '',
  error INTEGER CHECK (error IN (0, 1)),
  at REAL NOT NULL,
  PRIMARY KEY (tool_call_id, seq)
) STRICT;
