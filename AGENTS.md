# AGENTS.md — VOCA

VOCA v4 is a local voice assistant: LiveKit carries the voice, audio.cpp
recognises and speaks, llama-server answers, and longer work is delegated to
Hermes. This file is the working contract for agents and contributors.

## Layout

- `agent/` — the Python package `voca` (uv project, Python 3.13). `voca web`
  serves the page, `/lab.html`, `/manifest.webmanifest`, `/sw.js` and the icons (`icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon.png`) — the root files of `web/dist` listed in `ROOT_FILES` of `app/web.py` —, `GET /healthz`, `POST /api/token` (a token that dispatches the agent `voca`) and `/api/models`
  («Model memory», README 1.4); `voca models` is the model unload and load CLI.
  `voca agent {dev|start|console}` runs the LiveKit worker: `app/worker.py`
  (prewarm, entrypoint, `WorkerOptions` with `agent_name` `voca`, run as an
  `AgentServer` with a `worker_registered` handler), `app/dispatch.py` (on every
  worker registration: a `user-*` in the room `voca` and no agent →
  `create_dispatch`, unless a `voca` dispatch younger than 10 s is pending),
  `app/wiring.py` (the plugins, `PreparedTTS`, `build_session`,
  `SpeechLanguageClient`), `conversation/`
  (`VocaAgent`: the tool-call markup filter, text calls turned into tool calls (`speech/calls.py`, only the tools of the turn) and the limit of four calls a turn in `llm_node`, one non-streamed repeat of an empty streamed model turn (`make_complete` of `app/wiring.py`, `llm_retry`) and the fixed phrase after a second empty one unless `tool_choice` is none, the `delegate`,
  `list_tasks`, `task_status`, `list_notifications`, `cancel_task`, `steer_task`, `unload_models`, `load_models` and `mute_microphone`
  tools, the exact command «Отключись» intercepted first in `on_user_turn_completed`, the `skill_write` tool with the background skill writer and its `skill:` announcements in the event speech, the fixed phrase while `llm` is unloaded and the load words in `on_user_turn_completed`, the delegation facts in the context and speech about results and failures in the main model's words (`generate_reply` with a one-turn record that carries the whole result up to 2000 characters, the tools keep 300, after `[agent].event_silence_s` of silence or at the end of the agent's answer), the notice of approval requests as a fixed phrase in the event speech and the reminder before the expiry, the notification stream in `on_user_turn_completed` (opened by the sorter's `read` answer unless its `route` answer is `work` above the threshold, the requests read by a template, the answers by the `stream` question, thresholds by danger, 0.5 s of silence before the answer to Hermes, a question answered by a side call of the main model outside the session), the fixed phrase after a button, the cut of task ids `call_…` in `llm_node`, the answer to a Hermes question owned by the code: every reply while a task waits and its question is the agent's latest utterance goes to the sorter's `answer` question (`answer` → `/clarify`, `ask` → a side call of the main model and the question repeated, `other` → an ordinary turn and one reminder); `steer_task` refuses a `waiting_answer` task, the own tools from `voca.tools` passed as `tools=`; `say_filler`, the reply sorter in `stt_node` (while the agent's reply sounds or is paused) and in `on_user_turn_completed` (in silence and before the reply's first sound; a reply that glues is never noise), the glue of unanswered fragments, `delegate` held until `[agent].action_silence_s` of user silence, instructions with the memory block, accepting a finished
  summary and the emergency context trim in `on_user_turn_completed`, the threshold trigger `maybe_compact`,
  the idle and daily check `check_due`, failures spoken aloud;
  `instructions.py`: `InstructionLoader` with the last valid set and the skills listing after `agent.md`; `skills.py`: the parse of `SKILL.md`, the name and length checks, the listing and the skipped skills, the skill writer's prompt, the parse of its answer (`invalid`, `taken`) and the outcome phrases (pure); `memory.py`: the memory header, reading `[memory].path` and composing it with the instructions, the extraction prompt, the file sections and the operations, the limit (pure); `context.py`: `trim_chat_ctx` — the emergency path at
  `hard_limit`; `approval_stream.py`: the notification stream — the queue, the phrases and the read template, the side-call prompt, the step of an answer by thresholds of danger, the re-ask for `high` (pure); `verdict.py`: the body and the answers of the sorter questions `kind`, `read`, `stream`, `route`, `answer` (with three choices `answer`, `ask`, `other`) and the noise rule `drop` (pure); `route.py`: the work route: the decision, the task input, the phrase pool, the Hermes question texts: the gate's last phrase with the choices, the repeat template and the side-call prompt, the filler pools by tool kind with `pick_fresh` (no repeat of the last five) (pure); `decision.py`: `DecisionClient`, the HTTP adapter of `POST /v1/systemone` for the sorter; `glue.py`: the glue of an unanswered fragment with the next reply (pure); `descriptions.py`: the Russian descriptions of Hermes approval requests; `compaction.py`: the compaction plan and the summariser
  prompt; `memory_keeper.py`: the memory extraction every `every_turns` user turns — the turn count, the batch from the archive, the operations applied, the over-limit retry, the file and cursor writes, `memory_updated`/`memory_failed`; `summarizer.py`: the call to `[compression.model]`, `[memory.model]` and `[skills.model]`), `clientio/`
  (the `voca.cards` and `voca.history` channels, the `tasks` list on join, `actions.py`: the page's RPC, `browser.py`: the agent's RPC to the page, `toolcalls.py`: the labels of tool calls for the page (pure)), `telemetry/` (`.local/events.jsonl`), `session/`
  (`SessionStore`: the session snapshot and the archive in one SQLite file,
  «Session store»; `voca archive search`), `delegation/` (`DelegationService`:
  tasks given to A2A agents, each task routed to its agent, the state machine,
  polling, the deadline with `CancelTask`, `recover()`, `follow()` — the progress
  watcher of `SubscribeToTask` — `approve()` and `steer()` — text for a running
  task, the answer for a task waiting for an answer; `a2a.py` — the A2A client
  (`A2ABackend`, `connect`, the only status mapping), the VOCA control extension
  `docs/a2a-control-v1.md`; `sse.py` — the SSE frames of A2A streams, the step
  of an event, the `now` line and the step view (pure);
  `sqlite.py` — the task file `[delegation].path`; `events.py` — the event kinds (approval, question, result, failure) and states, the event on
  arrival; `danger.py` — the table of danger levels by Hermes descriptions; `voca bench delegate`), `models/`
  (`ModelControl` in `control.py`: the hybrid unload and load — `scripts/down.sh`/`up.sh`
  for `llm` and `decision`, audio.cpp for `asr` and `tts` — and the live state;
  `model.py`: the names, the state, the parsers, the `Models` port — pure), `tools/` (the main
  model's own tools: `clock.py` (`get_time`, `zoneinfo` only), `weather.py` (`get_weather`,
  Open-Meteo), `search.py` (`web_search`, Firecrawl `POST /v2/search`), `mypi.py`
  (`mypi_task_list`, `mypi_task_show`, `mypi_inbox` over the REST routes of `mypi serve` with a
  read token, GET only), `memory.py` (`MemoryTool`: `memory_read` and `memory_write` over
  `[memory].path`, atomic write, the `max_chars` limit), `turn.py` (`Turns`: the per-turn
  cache of repeats with `"repeated": true` (never for `memory_write`; a successful
  `memory_write` drops the cached `memory_read`), and the filler on the first own call), `skills.py` (`SkillsTool`: `skill_read` of a listed skill by name, the write of `skills/agent/<name>/SKILL.md` with the sha check and the removal of an agent skill's folder), `build.py` (`own_tools`,
  `read_secret`); `app/wiring.py` `make_tools` builds them from `[tools]`), `config.py`
  (`Settings`: the environment and the agent config file, «Agent config»).
  `agent/src/voca/speech/` prepares text before TTS: the tool-call markup
  filter, the cut of task ids `call_…` (`ids.py`), the parse of tool calls printed as text, `name{…}` and, for known tool names, `name(…)` (`calls.py`), LaTeX and tables, the quotes audio.cpp rejects (`„‟‚‹` → `«`,
  `“”›` → `»`), numbers as words; stress (`stress.py`) and the first fragment
  (`fragments.py`) are bench only.
  `markup`, `ids`, `calls`, `numbers`, `prepare`, `conversation/context`,
  `conversation/compaction`, `conversation/memory`, `conversation/approval_stream`, `conversation/descriptions`, `conversation/verdict`, `conversation/glue`, `conversation/route`, `conversation/instructions`, `conversation/skills`, `session/model`, `models/model`,
  `delegation/model`, `delegation/ports`, `delegation/service`,
  `delegation/events`, `delegation/danger` and `delegation/sse` are pure
  modules, which
  `tests/test_import_boundaries.py` checks.
- `hermes-a2a/` — the A2A bridge to the Hermes Runs API of the profile `voca`:
  its own uv project (Python 3.13, aiohttp and httpx), the package
  `hermes_a2a` (`server.py` — the JSON-RPC server and the streams, `runs.py` —
  the Runs API client, `mapping.py` — a run as an A2A task, pure, `card.py` —
  the Agent Card), tests against the fake Runs API `tests/fake_runs.py`, and
  `deploy/` with the user unit `voca-hermes-a2a.service.in` and the Traefik
  route `hermes-voca.yml`.
- `docs/` — `a2a-control-v1.md`, the VOCA control extension of A2A
  (approvals, questions, steering, stop, steps).
- `instructions.example/` — a sample `SOUL.md`, `user.md` and `agent.md` and the
  sample skill `skills/morning-brief/SKILL.md`; the real files live outside the
  repository, in `VOCA_INSTRUCTIONS_DIR`, which also holds `skills/` (system
  skills) and `skills/agent/` (the agent's skills).
- `config.example.toml` — a sample agent config; the real file is
  `~/.voca/config.toml` (`VOCA_CONFIG`), outside the repository.
- `web/` — the page (Vite + TypeScript, `livekit-client`); `pnpm --dir web build`
  writes `web/dist/`, which `voca web` serves. The model block is
  `web/src/models.ts`; `web/src/main.ts` derives the eye state and the ring
  marks from the room, the cards and the models.
  `web/lab.html` with `web/src/lab.ts` is the eye lab, the second Vite entry
  (`web/vite.config.ts`), served at `/lab.html`; `web/src/eye/` is the eye
  module — `mountEye(canvas)`, the fairy eye (Canvas 2D), the state table and palette (`look.ts`),
  the frame loop (`frames.ts`) and the ring (`ring.ts`); it does not import
  `livekit-client`; `web/src/level.ts` is the level 0..1 of an audio track
  (`levelDb` of `timing.ts`) — the agent's track for the eye and the
  microphone for its button.
  `web/public/` holds the web app manifest, `sw.js` (minimal, caches nothing;
  registered in `web/src/main.ts`) and the icons of the waiting eye; Vite
  copies them to the root of `web/dist/`.
- `bench/` — stand scripts and their reports; they run in the `agent/`
  environment (`bench/README.md`).
- `scripts/` — the stand: `up.sh`, `down.sh`, `run.sh` (the table of
  services), `systemd.sh` and `systemd/` (the unit template `voca.service.in`,
  `voca.target`, `voca-backup.service.in` and `voca-backup.timer`), `update.sh`,
  `backup.sh` (the daily copy of `~/.voca`), `hermes-a2a.sh` (install, status
  and removal of the A2A bridge on the Hermes host), `fetch.sh`, `env.sh`, `decision.sh`, the
  `SHA256SUMS` of every download, the audio.cpp `server.json` and
  `server-tts.json` templates, the voice samples in `voices/` and
  `llm-profiles/`, one llama-server model profile per file.
- `.local/` — only what VOCA itself creates: logs (on the direct path only), pid files, the assembled
  `server.json` and `server-tts.json`, recordings. Never committed.

## Checks

From the repository root:

```sh
(cd agent && uv sync --locked --group dev)
(cd agent && uv run --offline --no-sync ruff format --check src tests ../bench)
(cd agent && uv run --offline --no-sync ruff check src tests ../bench)
(cd agent && uv run --offline --no-sync mypy)
sqlite3 --version
(cd agent && uv run --offline --no-sync pytest -q)
(cd hermes-a2a && uv sync --locked --group dev)
(cd hermes-a2a && uv run --offline --no-sync ruff format --check src tests)
(cd hermes-a2a && uv run --offline --no-sync ruff check src tests)
(cd hermes-a2a && uv run --offline --no-sync mypy)
(cd hermes-a2a && uv run --offline --no-sync pytest -q)
pnpm --dir web install --frozen-lockfile
pnpm --dir web format:check
pnpm --dir web lint
pnpm --dir web typecheck
pnpm --dir web build
bash -n scripts/*.sh scripts/llm-profiles/*.sh
git diff --check
```

`scripts/backup.sh` and `agent/tests/test_backup.py` need the `sqlite3` CLI.

The tests need no network, no models and no livekit-server. CI runs exactly
these commands and never starts the stand. `scripts/fetch.sh --check` checks the
stand's downloads; it is a stand check, not a CI check.

## Stand variables

`scripts/env.sh` is the only place of defaults; every script sources it. It reads
`.env` from the repository root when present. `.env` is a bash file (copy
`.env.example`), and a value already set in the environment wins over it.
`voca web` and `voca agent` read the `VOCA_*` variables from the environment that
`scripts/env.sh` exports; they do not read `.env` themselves.

| Variable | Default | Meaning |
| --- | --- | --- |
| `VOCA_APPS_DIR` | `$HOME/Apps` | Root of downloaded tools, `apps/` in `SHA256SUMS` |
| `VOCA_MODELS_DIR` | `$HOME/models` | Root of downloaded models, `models/` in `SHA256SUMS` |
| `VOCA_LIVEKIT_BIN` | `$VOCA_APPS_DIR/livekit/1.13.11/livekit-server` | livekit-server release binary |
| `VOCA_AUDIOCPP_BIN` | `$VOCA_APPS_DIR/audio.cpp/0.9.4/audiocpp_server` | audio.cpp server release binary (CPU); its ggml libraries sit next to it |
| `VOCA_AUDIOCPP_CUDA_BIN` | `$VOCA_APPS_DIR/audio.cpp/0.9.4-cuda12.8/audiocpp_server` | audio.cpp server, CUDA 12.8 release build; the stand's TTS process (`scripts/server-tts.json`, `VOCA_TTS_PORT`) and the Qwen3-TTS bench server (`bench/server-qwen3.json`); its CUDA runtime libraries (cudart archive) and libnccl.so.2 (PyPI wheel) sit next to it; ggml is linked in |
| `VOCA_LLAMA_BIN` | `$VOCA_APPS_DIR/llama.cpp/llama-b12167/llama-server` | llama-server of the llama.cpp CUDA release; its libraries sit next to it |
| `VOCA_LLM_PROFILE` | `bolt-e4b` | llama-server model profile, `scripts/llm-profiles/<name>.sh`; only this model is loaded. `bolt-e4b` is the agent's model; `lfm2.5-2.6b` and `lfm3-1.7b` are alternatives, set explicitly |
| `VOCA_LIVEKIT_NODE_IP` | `127.0.0.1` | `--node-ip`: the address livekit-server announces for media |
| `VOCA_LIVEKIT_API_KEY` | `devkey` | Key that signs tokens; the built-in key of `livekit-server --dev` |
| `VOCA_LIVEKIT_API_SECRET` | `secret` | Secret that signs tokens; the built-in secret of `livekit-server --dev` |
| `VOCA_WEB_HOST` | `127.0.0.1` | Address `voca web` listens on |
| `VOCA_WEB_PORT` | `8083` | Port `voca web` listens on |
| `VOCA_PUBLIC_LIVEKIT_URL` | `ws://127.0.0.1:7880` | LiveKit URL returned with each token |
| `VOCA_LIVEKIT_URL` | `ws://127.0.0.1:7880` | LiveKit URL the agent worker connects to |
| `VOCA_AUDIO_URL` | `http://127.0.0.1:8082/v1` | audio.cpp API of the agent's STT |
| `VOCA_TTS_PORT` | `8085` | Port of the audio.cpp CUDA TTS process (127.0.0.1, `scripts/server-tts.json`) |
| `VOCA_TTS_URL` | `http://127.0.0.1:$VOCA_TTS_PORT/v1` | audio.cpp CUDA API of the agent's TTS |
| `VOCA_LLM_URL` | `http://127.0.0.1:8081/v1` | llama-server API of the agent's LLM |
| `VOCA_DECISION_MODEL` | `$VOCA_MODELS_DIR/LiquidAI/d1-2B-Q4_K_M.gguf` | GGUF of the decision model for `scripts/decision.sh` |
| `VOCA_DECISION_PORT` | `8086` | Port of the decision model's llama-server (127.0.0.1) |
| `VOCA_DECISION_THREADS` | `4` | CPU threads of the decision model (`-t`) |
| `VOCA_DECISION_NGL` | `99` | GPU layers of the decision model (`-ngl`); `0` runs it on the CPU |
| `VOCA_DECISION__URL` | `http://127.0.0.1:$VOCA_DECISION_PORT` | `[decision].url` of the agent: where it asks the decision model |
| `VOCA_AGENT_PORT` | `8084` | Health port of the agent worker (127.0.0.1) |
| `VOCA_STATE_DIR` | `$VOCA_ROOT/.local` | Directory of `events.jsonl`: the agent, `voca web` and `voca models` write there |
| `VOCA_NO_SYSTEMD` | empty | `1` — `scripts/up.sh` starts directly through `nohup`, as `--direct`; inherited by what it starts |
| `VOCA_BACKUP_DIR` | empty | Directory of the copies of `~/.voca` made by `scripts/backup.sh` (absolute; 14 newest kept); empty — `backup.sh` refuses and `scripts/systemd.sh install` leaves out `voca-backup.timer`; set only in `.env` |
| `VOCA_HERMES_URL` | empty | Hermes URL; `https://hermes-voca.priney.com` (the Hermes profile `voca`) on the stand. While there is no `[[delegation.agents]]`, the agent (`voca bench delegate`, the `delegate` tool) builds the agent `hermes` from it: card `<URL>/.well-known/agent-card.json`, JSON-RPC `<URL>/a2a` (the bridge `hermes-a2a`); `bench/hermes_runs.py` still calls the Runs API there |
| `VOCA_HERMES_KEY` | empty | `API_SERVER_KEY` of the Hermes profile `voca`; the key of the agent `hermes` (the bridge passes it to Hermes) and of `bench/hermes_runs.py`; a secret, only in `.env` |
| `VOCA_HERMES_A2A_SSH` | `pi` | SSH host of `scripts/hermes-a2a.sh`: where the A2A bridge runs |
| `VOCA_HERMES_A2A_DIR` | `Apps/voca-hermes-a2a` | Directory of the A2A bridge on that host, relative to its home |
| `VOCA_LITELLM_KEY` | empty | LiteLLM virtual key `voca` for `https://litellm.priney.com` (the session summariser, the memory model and the skill writer); a secret, only in `.env` |

Everything downloaded lives outside the clone, in the machine's shared
directories `~/Apps/<tool>/<version>/` and `~/models/`; a variable with that
default names each path. `devkey`/`secret` cannot change without a
livekit-server config.

### Agent config

The agent's behaviour lives in `~/.voca/config.toml`, outside the repository;
`VOCA_CONFIG` sets another path, and `config.example.toml` is the sample. A
missing file means the defaults of `Settings` (`agent/src/voca/config.py`). The
file is read at the start of each job; there is no hot reload.

Sources in order: constructor arguments → environment → file → defaults. A
one-off override for one run is `VOCA_<SECTION>__<FIELD>`, e.g.
`VOCA_COMPRESSION__THRESHOLD=0.08` or `VOCA_COMPRESSION__MODEL__TIMEOUT_S=9`.
The former flat names of these settings (`VOCA_` plus the field name, without
a section) are no longer read.

- `[model]` — the context window, the reasoning budget, sampling.
- `[agent]` — the pipeline settings (G5/G6 tune them), `glue_window_s` (3.0: an
  unanswered fragment and the next reply within this gap are one turn),
  `action_silence_s` (0.5: `delegate` waits this much user silence, after the
  final transcript of any speech that came after the last one, at most 3 s) and
  `event_silence_s` (1.5: the silence of both the user and the agent before the
  agent speaks about waiting results and failures; at the end of the agent's
  answer it speaks at once).
- `[session]` — the session history file and how much of it a client gets.
- `[memory]` — the memory file `path`, `every_turns` (10: user turns between extraction runs; 0 — off) and `max_chars` (2200: the hard limit of the file).
- `[memory.model]` — the memory model.
- `[skills]` — `max_description_chars` (200) and `max_body_chars` (4000): a
  skill over either is skipped with a `skill_skipped` row; `max_listed` (20):
  the listing holds the first skills, system skills first; `context_items` (20):
  the items of the live history (messages, calls and results) in the skill
  writer's snapshot.
- `[skills.model]` — the skill writer of `skill_write`; it runs only with
  delegation on.
- `[compression]` — the compression triggers and the trim.
- `[compression.model]` — the summariser.
- `[delegation]` — the task file, the run deadline, `approval_timeout_s`
  (300: Hermes `approvals.timeout` of the `voca` profile) and
  `approval_reminder_s` (60: the reminder before the expiry; 0 — off),
  `answer_timeout_s` (300: VOCA answers a Hermes question «Пользователь не
  ответил.» after it), `[[delegation.agents]]` (the A2A agents of `delegate`:
  `name` (`[a-z][a-z0-9_-]{0,31}`, unique), `card_url`, `token_env` (the
  environment variable with the key), optional `url` (default: the JSONRPC
  address of the card); the first one is the default; without the list the
  agent `hermes` is built from `VOCA_HERMES_URL` and `VOCA_HERMES_KEY`; with two
  or more `delegate` gets the argument `agent`).
- `[decision]` — the decision model of the reply sorter and the notification
  stream: `enabled` (true; false — nothing is approved or denied by voice, the
  buttons answer), `url` (`http://127.0.0.1:8086`, env `VOCA_DECISION__URL`,
  set by `scripts/env.sh`), `model` (`d1-2B`), `timeout_s` (1.5, the HTTP
  timeout); the sorter questions `sorter_instructions` and `sorter_criteria`
  (exactly `noise`, `reply`), `sorter_read_instructions` and
  `sorter_read_criteria` (exactly `read`, `other`: asked while requests wait),
  `sorter_stream_instructions` and `sorter_stream_criteria` (exactly
  `approve`, `deny`, `next`, `repeat`, `ask`, `exit`, `other`: asked in the
  stream), `sorter_route_instructions` and `sorter_route_criteria` (exactly
  `work`, `quick`, `talk`, `steer`, `end`: asked with every plain and read sort;
  `quick` names the skill commands: create, edit, remove, list; `work` names
  looking at commits or code and taking on a PR; the whole route prompt with the
  longest phrase must stay within the 512-token batch of d1-2B),
  `route_threshold` (0.4: the confidence of a `work` answer needed to give the
  reply to Hermes in code, without the main model);
  `sorter_answer_instructions` and `sorter_answer_criteria` (exactly `answer`,
  `ask`, `other`: asked for every reply while a task waits for an answer to a
  Hermes question, the question and its choices as the agent's last phrase),
  `answer_threshold` (0.7: the confidence of an `answer` answer needed to send
  the whole reply to Hermes in code, and of an `ask` answer needed to explain
  the question by a side call; below it the turn is ordinary),
  `answer_check_low` (0.3, at most `answer_threshold`: from it up to the
  threshold an `answer` answer is checked by a side call of the main model,
  whose JSON choice decides); `sorter_call_instructions` and
  `sorter_call_criteria` (exactly `call`, `other`: asked together with `kind`
  and `route` only when the caller requests it, `call=True`; the agent's names
  come in the state line «имя агента»; VOCA-82 measures it on the text corpus,
  the threshold `call_threshold` is proposed in `bench/report_decision.md`);
  `threshold_low`, `threshold_medium`, `threshold_high` (0.45, 0.50,
  0.59: the confidence of an `approve` or `deny` answer in the stream needed
  to act on a request of that danger level);
  `sorter_timeout_s` (0.3); `sorter_keep_words` (single words; a reply with
  one of them is never noise; the default includes the stop commands), `sorter_max_words` (4: only a reply of at most
  this many words is dropped as noise), `sorter_min_words` (2: when the sorter
  fails while the agent speaks, a reply with fewer words and no keep word is
  dropped). Empty texts and a missing or an unknown criterion are refused.
  The keys removed in VOCA-61 — `sorter_relation_instructions`,
  `sorter_relation_criteria`, `sorter_target_instructions`,
  `sorter_target_request`, `sorter_target_unclear`, `threshold_deny` and
  `clarify_limit` — are unknown keys now: a config that still has them is
  refused until they are deleted; VOCA-75 reintroduced
  `sorter_answer_instructions` and `sorter_answer_criteria` for the `answer`
  question. The question texts live
  here; the phrases of the notification stream and the one-turn record about
  results the agent gives the main model are code constants. The model file is not here: `VOCA_DECISION_MODEL` for
  `scripts/decision.sh`.
- `[models]` — model unload and load (README 1.4): `root` (default: the clone
  the package runs from; env `VOCA_MODELS__ROOT`; `scripts/up.sh`,
  `scripts/down.sh`, `.local/run/<service>.pid`, `.local/server.json` and
  `.local/server-tts.json` are
  read from it) and `load_words` (single words; while `llm` is unloaded a reply
  with one of them loads every model; the first one is spoken in the reply; an
  empty list is refused).
- `[activation]` — wait mode (README 1.1 «Wait mode»): `enabled` (default
  `false`: the agent hears everything; `true` starts every job waiting), `names`
  (single words, default `["джарвис", "jarvis"]`, lowercase with ё as е; a word one
  letter away from a name of four letters or more also counts; an empty list is
  refused), `call_threshold` (the decision model's `call` confidence that wakes
  the agent; default 0.7: the live stand on 2026-12-07 found 0.8 too strict,
  `bench/report_decision.md`, VOCA-82),
  `end_threshold` (0.85, `bench/report_decision.md`, VOCA-83: the `route` confidence of an `end` answer — the user
  ends the conversation — that returns to waiting with «Жду обращения.»; such a
  reply over the agent's speech is not dropped as noise; a turn made of several
  replies ends only by a stop phrase),
  `stop_phrases` (commands, applied before `end` with the decision model on or
  off: in the conversation a reply whose words without the name equal one of
  them, ё as е, or whose every non-empty clause between punctuation marks
  (`, . ; ! ? : …`, a dash) equals one of them, returns to waiting; default
  «отбой», «спасибо всё», «всё», «всё пока», «пока», «жди обращения», «ждать
  обращения», «хватит», «на сегодня всё», «всё хватит», «хватит на сегодня»,
  «на сегодня хватит», «мы закончили», «закончили»; «стоп» and «стой» are not stop
  phrases, they stop the agent's speech; while the approval stream is open
  neither `end` nor a stop phrase applies: the reply goes to the stream, whose
  `exit` move closes it, and the mode stays; a reply that is exactly
  «Отключись» once the activation names are stripped is never ended by either
  nor dropped as noise over the agent's speech, in any mode;
  `on_user_turn_completed` handles it first: «Отключаюсь.» and
  `browser.leave()`, or «Не удалось отключиться.» without a browser; the main
  model is not called), `idle_s` (30: seconds since the
  last activity on either side — a speech state change or a final transcript —
  that return to waiting when nothing pauses it then; paused while the approval
  stream is open and while Hermes waits for an answer or an approval), `call_timeout_s` (1.5, above 0: the decision model's deadline for a
  reply heard while waiting, the `wait` branch; other replies keep
  `[decision].sorter_timeout_s`).
- `[tools]` — the main model's own tools (README 1.1 «Own tools»): without the
  section only `get_time` is on; the section turns on `get_weather` with
  `weather_city` (the default city; empty — the agent asks); `firecrawl_key_file`
  turns on `web_search`; `mypi_url` with `mypi_token_file` turns on `mypi_*`, and
  `mypi_inbox_to` is the default inbox recipient; `timeout_s` (8). Keys and tokens
  are read only from the files: `firecrawl_key` or `mypi_token` in the file is
  refused; a missing or empty file turns the tool off with a warning naming only
  the path.

`[session].history_on_join` is how many archive rows a joining client gets
in `voca.history` («Client channel»); `[session].path` is the session store
(«Session store»).

`[memory].path` (default `~/.voca/memory.md`, env `VOCA_MEMORY__PATH`) is the agent memory file («Agent memory»); VOCA loads it and the memory model rewrites it («Agent memory», «Extraction»). It is backed up with `~/.voca/` (E5).

`[delegation].path` (default `~/.voca/tasks.sqlite3`, env
`VOCA_DELEGATION__PATH`) is the task file, tables `tasks`, `events` and `steps`; the schema is 7 (`agent` in `tasks`: the name of the task's delegation agent, `NULL` — the first agent; migration 6 → 7 adds it; `question` in `tasks`: the open Hermes question of a `waiting_answer` task — `request_id`, `execution_generation`, `question`, `choices`, `multi_select`, `asked_at`; migration 5 → 6 recreates `tasks` and `events` (new table, copy, drop, rename) and keeps every row and event id; `input` in `tasks`: the text sent to Hermes, on every launch and relaunch, when it differs from `text`; `steps`: the last 20 steps of a task from the agent's `SubscribeToTask` stream — `seq`, `kind`, `tool`, `preview` (at most 200 chars), `error`, `at`; the preview is kept only here): the directory 0700 and the file 0600
when VOCA creates them, WAL, migrations by `user_version`; a newer schema is
refused. It is separate from the session store and is backed up with `~/.voca/`
(E5). `[delegation].run_timeout` (900 s, `VOCA_DELEGATION__RUN_TIMEOUT`) counts
from a task's creation; after it VOCA sends `CancelTask` to the run.

Trim: above `hard_limit · context_tokens` estimated tokens (`len(text) // 3`)
the oldest turns are dropped until `trim_to · context_tokens` remain. The rules
are `0 < trim_to < hard_limit < 1` and `threshold < hard_limit`. This trim is
now the emergency path; compaction («Context compaction») runs first.

`context_tokens` is kept equal to `-c 16384` in `scripts/llama.sh` by hand. At
the start of each job the agent reads `GET /props` of llama-server and writes a
`context_mismatch` line when `n_ctx` differs.

The summariser, memory model and skill writer key comes only from `VOCA_LITELLM_KEY` (the table above);
`litellm_key`, `api_key` and any unknown key in the file are rejected. The
Hermes URL and key come only from the environment (`VOCA_HERMES_URL`,
`VOCA_HERMES_KEY`); `hermes_key` in the file is rejected. The keys of the
`[[delegation.agents]]` live only in
environment variables, the one each entry names in `token_env`. A file
with an error makes `voca agent` print `конфиг не прочитан` with the path and
exit with code 1.

`VOCA_INSTRUCTIONS_DIR` (default `~/.voca/instructions`) is an environment
variable, not a file field. `[agent].aec_warmup` covers only the first N
seconds from the start of the session's first agent reply; later replies are
interruptible at once.

## Downloads

`scripts/SHA256SUMS` lists every download, one file per line, fields separated
by spaces, `#` starts a comment:

```
<sha256>  <root>/<tool>/<version>/<file>  <source>
```

- `<root>`: `apps` resolves to `$VOCA_APPS_DIR`, `models` to `$VOCA_MODELS_DIR`.
  The path is relative and has no `..`.
- `<source>`: `https://…` downloads the file; `tar:<archive>` extracts `<file>`
  from `<archive>`, where the member is `<file>` or `./<file>`;
  `untar:<archive>` unpacks the whole `<archive>` without its top-level
  directory; `zip:<archive>` extracts from the zip `<archive>` (a wheel) the
  one member named `<file>`, in any directory. The archive is in the same
  directory, listed on an earlier line.

`scripts/fetch.sh` walks the file in order. An existing file is verified and
never overwritten: a mismatch stops with «удалите файл и повторите». A missing
`https` file is downloaded to `<file>.part`, verified and moved in place; a
missing `tar:` or `zip:` file is extracted and verified (`zip:` reads the
archive with `python3`'s `zipfile`; none or several members of that name stop
the line). A missing `untar:` file unpacks
the whole archive into its directory without the archive's top-level directory,
keeping files that already exist, and is verified; the next lines of the same
archive then find their files and only verify them. Each line prints
`fetched <path>` or `ok <path>`. An unknown root, an absolute path or `..` stops
with the line number.

`scripts/fetch.sh --check` writes nothing and prints `OK`, `MISSING` or
`MISMATCH <path>` per line; it exits 1 when any line is not `OK`.

A new download (audio.cpp, llama-server, models) is one line in `SHA256SUMS`
plus a path variable with its default in `scripts/env.sh` and `.env.example`.
The audio.cpp CUDA build lives in its own version directory 0.9.4-cuda12.8: its library names match the CPU build in 0.9.4.
Its `audiocpp_server` has RUNPATH `/usr/local/cuda/lib64` and needs
`libnccl.so.2`, which neither audio.cpp archive carries: it comes from the
PyPI wheel `nvidia-nccl-cu12` 2.32.3 (`zip:`), and the server runs with
`LD_LIBRARY_PATH="$(dirname "$VOCA_AUDIOCPP_CUDA_BIN")"`.

## Stand

`scripts/run.sh [--check|--wait|--clean|--vars|--unit] <service> [pid]` is
the only table of services: their checks, commands, ready URLs and timeouts.
Without a mode it checks the service, writes its own pid to
`.local/run/<name>.pid` and `exec`s the command (`audiocpp.sh`, `llama.sh` and
`decision.sh` `exec` in turn, so the pid is the binary's). `--check` only
checks; `--wait <service> [pid]` polls the ready URL every 0.5 s up to the
service's timeout (20 s; 120 s for `audio`, `tts`, `llm` and `decision`; 60 s
for `agent`) and stops early when the pid dies; `--clean` removes the pid file
when its pid is dead; `--vars` prints the variables that reach the service
(all exported `VOCA_*` but `VOCA_ROOT` and `VOCA_NO_SYSTEMD` for `web` and
`agent`); `--unit` exits 0 when `systemctl --user show` finds
`voca-<service>.service` loaded with this clone as `WorkingDirectory`.
`agent` runs `voca agent start`; it is ready when
`http://127.0.0.1:$VOCA_AGENT_PORT/` answers 200 (503 until the worker has
registered with livekit-server).

`scripts/up.sh [--direct] [livekit|audio|tts|llm|decision|web|agent …]` (no
arguments: all seven) checks every named service first and starts nothing when
a check fails: the binary or build exists, the service is not already running,
its ports are free. It then starts them in order, each by one of two paths. When
`run.sh --unit` finds this clone's unit, it runs `systemctl --user start
voca-<name>.service`, which returns after the health check, and the log is
`journalctl --user -u voca-<name>`. Before that it compares the values of the
names from `run.sh --vars` against a clean environment (`HOME`, `PATH` and
`scripts/env.sh`) and refuses with one line naming the differing variables,
`.env` and `--direct`. Otherwise — and always with `--direct` or
`VOCA_NO_SYSTEMD=1` — it starts `scripts/run.sh <name>` through `nohup` with
the log in `.local/logs/<name>.log` and waits with `run.sh --wait`. Either way
`run.sh` writes the pid file. `scripts/down.sh [names…]` stops them in reverse
order, `agent` first: for a service with this clone's unit it runs `systemctl
--user stop`, unless the pid file holds a live pid other than the unit's
`MainPID` (a process started with `--direct`), which it stops directly, as it
does in a clone without units.

`scripts/systemd.sh install [DIR] | uninstall` renders
`scripts/systemd/voca.service.in` into the seven `voca-<service>.service` and
copies `voca.target`, by default into `~/.config/systemd/user` with
`systemctl --user daemon-reload`; with `DIR` it only renders. `uninstall`
disables and stops them and removes the files. Both refuse when the installed
units belong to another clone (README 1.5). A host check, not a CI check:

```sh
tmp="$(mktemp -d)"
scripts/systemd.sh install "$tmp"
systemd-analyze --user verify "$tmp"/voca-*.service "$tmp"/voca.target   # no output
rm -rf "$tmp"
```

`scripts/update.sh` updates the stand in the clone whose units are installed.
It refuses, before any write, on a branch other than `main`, on a dirty tree
(untracked files count) and when `run.sh --unit` does not find this clone's
unit for one of the seven services. It then runs `git fetch origin main`,
`git merge --ff-only origin/main`, the build of README 1.1
(`uv sync --locked`, `pnpm --dir web install --frozen-lockfile`,
`pnpm --dir web build`) and `scripts/fetch.sh --check`, and runs
`scripts/systemd.sh install` when `scripts/systemd/` or `scripts/systemd.sh`
changed between the old and the new SHA. A failure before the restart runs
`git reset --keep` to the old SHA, reinstalls the units when they were
reinstalled, builds again and exits 1. It then runs `systemctl --user restart
voca.target` and checks each service in order: `run.sh --wait`, `ActiveState`
`active` and a `MainPID` other than `0` and the one before the restart; the
first failure prints the service and its `journalctl` tail and exits 1 without
a rollback. Last it runs `scripts/check-rtc.sh`, whose exit code is the result.
It does not touch `~/.voca`. A host check, not a CI check.

`scripts/audiocpp.sh [audio|tts] [--check]` runs one of two audio.cpp
processes (no mode: `audio`). `audio` renders `scripts/server.json` into
`.local/server.json` and uses `VOCA_AUDIOCPP_BIN` (CPU): Parakeet as `asr` in
`mode: offline` on port 8082. `tts` renders `scripts/server-tts.json` into
`.local/server-tts.json` and uses `VOCA_AUDIOCPP_CUDA_BIN`: Qwen3-TTS
1.7B-Base q8_0_v2 as `tts` in `mode: streaming` with `cuda_perf` and the voice
preset `clone-perf` (a clone of `scripts/voices/qwen3-vd-ru-f2.wav`) on
`VOCA_TTS_PORT` (8085). Both render with `envsubst '${VOCA_MODELS_DIR}
${VOCA_ROOT} ${VOCA_TTS_PORT}'` (`voice_ref` is `${VOCA_ROOT}/scripts/voices/…`),
then check that the mode's binary is executable, every model path and every
`voice_ref` of the rendered config exists and the port is free; with `--check`
it stops there, and `--check` without a mode checks `audio`, then `tts`.
Otherwise it `exec`s `audiocpp_server --config <rendered> --no-ui` (README
0.2); `tts` runs with `LD_LIBRARY_PATH` set to the binary's directory first.

`scripts/server.json` and `scripts/server-tts.json` set `"ui_management": true`:
audio.cpp then accepts an explicit `POST /v1/models/load`, which `voca models
load asr|tts` uses; the web UI stays off (`"ui": false`, `--no-ui`). `voca models unload|load llm|decision`
calls `scripts/down.sh` or `scripts/up.sh` for that one service (README 1.4),
which go through `systemctl --user` when the clone's units are installed.

`scripts/ruaccent-setup.sh` (bench only; the agent does not use ruaccent since
VOCA-55) verifies the ruaccent `koziev/` files in
`$VOCA_MODELS_DIR/ruaccent/accentuator-b78ae5e/` against `SHA256SUMS` and links
them into the `ruaccent` package of `agent/.venv`; it is idempotent, and
`bench/tts_pipeline.py` stops without the link.

`scripts/decision.sh [--check]` checks `VOCA_LLAMA_BIN`, the model
`VOCA_DECISION_MODEL` (LiquidAI `d1-2B-Q4_K_M.gguf`, in `SHA256SUMS`) and that
port `VOCA_DECISION_PORT` (8086) is free; with `--check` it stops there.
Otherwise it `exec`s llama-server with `--alias d1-2B`, `127.0.0.1:8086`,
`-c 2048`, `--parallel 1`, `-t $VOCA_DECISION_THREADS` (4), `-ngl
$VOCA_DECISION_NGL` (99: the GPU; `0` runs it on the CPU) and `--cache-ram
256`. The agent calls `POST /v1/systemone` for the reply sorter and the notification stream.

`scripts/llama.sh [--check]` sources the profile
`scripts/llm-profiles/$VOCA_LLM_PROFILE.sh` (README 0.3.1), which sets `model`
and `args`; an unknown profile or a missing profile file stops it. It then
checks that `VOCA_LLAMA_BIN` is executable, the profile's model exists and port
8081 is free; with `--check` it stops there. Otherwise it `exec`s llama-server
with the shared flags — `--alias "$VOCA_LLM_PROFILE"`, `--jinja`,
`127.0.0.1:8081`, `-c 16384`, `-fa on`, q8_0 KV cache, `--parallel 1`, `-t 2`,
all layers on the GPU — plus the profile's `args`. Extra arguments are
appended to the command. Sampling is set on the server by the profile, from
the model card; the client sends `thinking_budget_tokens` and only the sampling
values set in `[model]` («Agent config»).

livekit-server runs as `--dev --logging.level info --bind 0.0.0.0 --node-ip "$VOCA_LIVEKIT_NODE_IP"` (`scripts/run.sh`).

`scripts/check-rtc.sh [page-url]` (default `http://$VOCA_WEB_HOST:$VOCA_WEB_PORT`)
checks LiveKit signalling as a real client would. It takes a token from
`<page-url>/api/token`, maps the returned `url` (`ws`/`wss`) to `http`/`https`,
and expects `200` from both validate paths of livekit-client:

- `/rtc/validate?access_token=<token>` — the v0 signal path;
- `/rtc/v1/validate?access_token=<token>&join_request=<…>` — the v1 path, which
  livekit-server rejects with 400 `join_request is required` without the second
  parameter.

`join_request` is generated, never hard-coded, the same way livekit-client 2.23
builds it in `createJoinRequestConnectionParams`: a `livekit.JoinRequest` with
`ClientInfo` (`sdk` JS, `version` from `web/package.json`, `protocol` 17 and
`client_protocol` 2 — the client's `protocolVersion` and `clientProtocol`) and
`ConnectionSettings(auto_subscribe=True)`, gzip-compressed into a
`livekit.WrappedJoinRequest` (`compression` GZIP), URL-safe base64. The protobuf
classes come from `livekit-api` in the `agent/` environment.

## Client channel

- The agent sends a JSON `state` message on the text stream topic
  `voca.cards`: `{"type": "state", "instructions_sha256",
  "instructions_source": "fresh"|"last_valid", "instructions_error":
  string|null, "components": {"stt", "llm", "tts": "ok"|"down"}, "mode":
  "off"|"wait"|"talk", "active": "user-<device>"|null}`. `mode` is the wait mode of the agent (README 1.1
  «Wait mode»): `[activation].enabled` at job start, then the voice (the
  name), the idle timeout, an `end` answer of the decision model or a stop
  phrase, a Hermes announcement or the page's buttons; the message goes out on
  every change of `mode`.
- The message goes out at the start of the session, when a participant
  connects and on every change.
- `active` is the active device: the one `user-*` participant the agent
  listens to and speaks through, or `null`. A `user-*` participant that
  connects while `active` is `null` becomes active («auto if empty»).
  `voca.claim` with `{}` makes the caller (`caller_identity`, a `user-*` in the
  room) active and answers `{"ok": true}`; any other caller or payload gives
  «неверный запрос». When the active participant leaves while others stay,
  `active` is `null` until a `voca.claim` or a new connect; a short
  reconnect keeps it. RoomIO is linked to the active participant, and by the
  track subscription permissions only it receives the agent's audio.
  `voca.approve`, `voca.cancel_task` and `voca.activation` from a participant
  that is not active give `{"ok": false, "error": "устройство не активно"}`.
  `state` and `tasks` go to a connecting participant from the active-device
  logic; on `voca.claim` the agent sends `tasks` and `history` to the new
  active participant again. Hermes events are delivered only while there is
  an active device. A connected page that is not the active device shows
  «отключено», where the agent is and «Активировать здесь», hides the mode
  switch, the dock, the component and instruction rows of «Ещё», the tasks and
  the chat, does not publish
  the microphone and plays only the agent's audio.
- A component is `down` after an unrecoverable error and `ok` after the first
  metric of that stage.
- `instructions_error` is an addition to `derive:eb1id854:§5`;
  `components.hermes` is not sent: tasks travel as `task` messages.
- The agent sends a JSON `task` message on `voca.cards` on every change of a
  task given to Hermes: `{"type": "task", "tool_call_id", "status":
  "queued"|"running"|"waiting_approval"|"waiting_answer"|"unknown"|"succeeded"|"failed",
  "text", "result": string|null, "error": string|null, "created_at",
  "delivered_at": number|null, "approval": {"description", "command",
  "choices", "request_id"}|null, "question": {"question", "choices"}|null}`.
  `approval` is set only while the task is `waiting_approval`, `question` only
  while it is `waiting_answer`. `task`, `state` and `tasks` share one send chain, so
  their order is kept. The agent sends them from the `delegate` tool, its
  watchers and the delivery.
- The agent sends a JSON `tasks` message on `voca.cards` to one participant
  (`destination_identities`): `{"type": "tasks", "tasks": [...]}` — the same
  objects without `type`, every task in `[delegation].path`, newest first, no
  limit. Like `history`, it goes out when a participant connects and after
  `ctx.wait_for_participant()` for a participant that joined before the job,
  each time after `state`. When the task file does not open, the agent logs
  `task store not opened` to the worker log (`journalctl --user -u voca-agent` under the units, `.local/logs/agent.log` on the direct path), keeps running and sends
  no `tasks` message.
- The agent sends a JSON `tool` message on `voca.cards` when a tool call starts
  and when it ends: `{"type": "tool", "call_id", "name", "text", "skill":
  bool, "status": "running"|"done"|"error"|"cancelled", "at"}`. The source is
  livekit's `tool_execution_updated` (`ToolCallStarted`, `ToolCallEnded`); `at`
  is the start of the call and stays the same in both messages. `delegate` is
  not sent: its Hermes card shows it. `text` is the label from
  `clientio/toolcalls.py`: the tool name and a short key argument, at most 120
  characters, without the free text of the arguments and without the result;
  `skill` is true for `skill_read` and `skill_write`. `tool` shares the send
  chain of `state`, `task` and `tasks`. The page updates the chat row of a call
  by `call_id`, and the latest running label is the `hint` while no subtitle
  shows.
- The page replaces its task block with every `tasks` message; a `task`
  message updates one card by `tool_call_id`, and a new one goes on top.
  The page keeps every card, while the requests list shows only
  `waiting_approval` and `waiting_answer` cards; a card that leaves these
  statuses leaves the list. The badge of the «Запросы» button is
  `ringMarks().pending`, the same count as the ticks on the ring, and 0 in
  `offline` and `inactive`.
- The task block is separate from the transcript: neither `history` nor a
  disconnect clears it. A card in the list shows its kind («Подтверждение»
  for `waiting_approval`, «Вопрос Hermes» for `waiting_answer`), its age and
  a title (`description` or `question`, otherwise the text), without the
  result, the error and «озвучено». A `waiting_approval` card also shows the
  `command` in one line cut to 120 characters and the buttons «Да» and «Нет»
  (aria-labels «Подтвердить», «Отклонить»; only with a `request_id`); every
  card in the list has «Отменить». A `waiting_answer` card shows the choices
  and «ответьте голосом»; it has no answer buttons, the answer is spoken.
- The state word is the eye state («нет связи», «отключено», «спит», «жду
  обращения», «слушает», «думает», «говорит»); the label «переподключение
  через N с» lives in the subline of the «нет связи» screen. The mode switch
  shows «Слушаю всё» (`off`) or «Жду имени» (`wait`, `talk`) and opens a
  popover with both; «Жду имени» is enabled in `off` and `talk`, «Слушаю всё»
  in `wait` and `talk`; they call `voca.activation` with `wait` and `off`; both are disabled without a
  connection or a known mode and while the call runs; an error shows
  «ошибка: …». On a change from `wait` to `talk` the page plays one Web Audio
  tone (880 Hz, 150 ms); the audio context is unlocked by «Подключиться», the
  mode pill and the mode items; the first `state` after a (re)connect plays nothing.
- The page calls RPC methods of the agent participant (the one with
  `lk.agent.state`): `voca.approve` with `{"tool_call_id", "request_id",
  "choice": "once"|"deny"}` and `voca.cancel_task` with `{"tool_call_id"}`,
  response timeout 45 s; `voca.cancel_task` answers once the cancel has
  started, its outcome comes as a `task` message. The answer is `{"ok": true}` or `{"ok": false,
  "error"}`; an invalid payload gives «неверный запрос». The agent answers a
  request only when `request_id` matches the waiting one, puts a fact into the model's
  context, and the agent says the fixed phrase «Разрешил.» or «Отклонил.» in the
  event speech.
- `voca.activation` with `{"mode": "off"|"wait"}`: registered always, with or
  without Hermes; it answers `{"ok": true}` right after the switch (the same
  mode is a no-op), the new mode arrives as a `state` message; any other
  payload, `"talk"` included, gives «неверный запрос». The choice lasts until
  the agent restarts; then the mode comes from `[activation].enabled` again.
  The switch always acts, also while the approval stream is open or Hermes
  waits for an answer or an approval: while waiting, a spoken answer to an
  open request needs the name; the card buttons keep working.
- The agent calls RPC methods of the active `user-*` participant:
  `voca.microphone` only with `{"enabled": false}` (any other payload gives
  «неверный запрос») and `voca.leave` with `{}`. The answer is `{"ok": true}`
  or `{"ok": false, "error"}`, response timeout 5 s. On `voca.leave` the page
  answers and after 250 ms disconnects the way the «Отключиться» button does;
  the agent counts `RECIPIENT_DISCONNECTED` (1503) as success. Only the page's
  button turns the microphone on; the flag lives until the page reloads.
- The agent sends a JSON `history` message on the text stream topic
  `voca.history` to one participant (`destination_identities`):
  `{"type": "history", "session_id", "items": [{"id", "at", "who":
  "вы"|"агент"|"сжатие"|"инструмент", "text"}]}`; an `инструмент` item also has
  `name`, `skill` and `status` (`done`|`error`), and its `text` is the label of
  the `tool` message.
- `items` are the last `[session].history_on_join` (default 50) `user`,
  `assistant` and `summary` rows of the open session's archive, oldest first;
  `id` is the archive's `item_id`, a `summary` has an empty `text`. The
  `tool_call` rows, except `delegate`, count in the same `history_on_join`
  rows; their `status` is `error` when the paired `tool_result` has
  `is_error`. The `tool_result` rows are not sent.
- The message goes out when a participant connects and after
  `ctx.wait_for_participant()` for a participant that joined before the job; a
  first join can therefore get it twice. Sends are chained, the archive is read
  at send time.
- On every `history` the page clears its transcript, draws the items
  (`сжатие` as the line «— контекст сжат —», `инструмент` as the row «label ·
  status») and appends live
  `lk.transcription` segments after them.
- The page sends the agent JSON on the text stream topic `voca.metrics`:
  `{"type": "client_e2e", "seq", "client_e2e_ms", "speech_ms"}`, one message
  per pair «end of speech → first agent sound».
- A pair opens when the agent's `lk.agent.state` turns `thinking`, or
  `speaking` straight from `listening`; one pair per transition, none while
  the agent is `speaking`. End of speech is the last microphone frame before
  that transition above both the noise floor (the 10th percentile over 3 s)
  + 15 dB and the utterance's peak − 20 dB, the utterance at least 150 ms
  long; the microphone is ignored while the agent is `speaking`. The first
  sound is the first frame after the transition where the agent's remote
  track stays above −50 dBFS for two 10 ms ticks.
- The agent writes a JSONL `client` row; an invalid message only logs a
  warning.
- The page reads the model state by polling `GET /api/models` of `voca web`
  every 5 s and after every action (README 1.4), not through `voca.cards`.

## Session store

- The file is `[session].path` (default `~/.voca/sessions.sqlite3`, env
  `VOCA_SESSION__PATH`). When the agent creates it, the directory gets 0700
  and the file 0600. The file is in WAL mode, so `-wal` and `-shm` lie beside
  it; migrations follow `user_version`. A schema newer than the agent or any
  error opening the file stops `voca agent`: exit code 1 and the line
  `хранилище сессии не открыто`.
- Tables: `sessions` (`id`, `started_at`, `ended_at`, `end_reason`,
  `context_json`, `context_at`, `compacted_at`, `summary_count`); `messages`,
  append-only (`kind` user/assistant/tool_call/tool_result/summary, `item_id`,
  `call_id`, `name`, `text`, `data_json`; `UNIQUE (session_id, item_id)`);
  `messages_fts` (`unicode61 remove_diacritics 2`).
- Restore: at the start of each job the open session (`ended_at IS NULL`) is
  lifted into `VocaAgent(chat_ctx=…)`, and the agent writes a
  `session_restored` line (`session_id`, `items`, `estimate`). `session` in
  the JSONL stays the job id.
- Snapshot: `to_dict(exclude_function_call=False, exclude_timestamp=False,
  exclude_config_update=True)` without system and developer messages; the
  instructions come from `InstructionLoader`. The trim and compaction change
  only the snapshot; archive rows stay.
- Writes: one transaction «new rows + snapshot» after each `turn` line and
  when the job stops and after a summary is adopted (`summary` row,
  `compacted_at`, `summary_count`; «Context compaction»). Tool calls and results wait for the next boundary. A
  failed write gives a `session_write_failed` line (`error`), and the rows
  stay in the buffer.
- Search: «ё/Ё» is folded to «е/Е» in the triggers and in the query; the
  tokenizer does not do it. The stock FTS `'rebuild'` would reindex without
  the fold: rebuild with `'delete-all'` and `INSERT … SELECT id,
  replace(replace(text,'ё','е'),'Ё','Е') FROM messages` (as the comment in
  `001-session.sql` shows).
- Memory read: `SessionStore.after(message_id, limit)` returns `user` and
  `assistant` rows with `id > message_id` across all sessions, by `id`, at
  most `limit`; the schema is unchanged.
- `voca archive search <query> [--limit N]` (default 20): FTS5 syntax; another
  word form is found with the prefix `word*`. An output line is `id`, time,
  `kind` and the `snippet` with `[…]`. An invalid query or a missing file
  gives exit code 2, and no file is created.
- The file is the only copy of the history; its backup is E5 (the `~/.voca/`
  directory).

## Context compaction

- Mechanism: Hermes `3cbe7b1` `agent/context_compressor.py`, the tail by the
  `legacy` formula.
- Trigger: after each agent reply (`agent_state_changed` → `listening`), when
  the estimate `len(text) // 3` over the context is at least
  `threshold · context_tokens`; `threshold = 0` turns it off. At most one
  request runs at a time; a new trigger while one runs is ignored.
- Idle and daily triggers:
  - `idle_hours` (0 — off): the time since the last message (user,
    assistant, tool call or result; the summary does not count) is at least
    `idle_hours`;
  - `daily_at` (`""` — off): the latest `HH:MM` boundary in the host's local
    time (`datetime.fromtimestamp`, no time zone setting) is later than the
    last compression, or the session start if there was none;
  - both need a message newer than the last compression and a context above
    `tail_ratio · threshold · context_tokens`; idle wins when both are due;
  - checked at the start of a job after the first participant, on
    `participant_connected` of `user-*` and at every turn boundary in
    `on_user_turn_completed`, after the adoption and the trim; there is no
    timer;
  - the same background summary as the threshold, adopted one turn later;
    the first reply after joining may still use the full context; `trigger`
    is `idle` or `daily` in `compaction` and `compaction_failed`;
  - the last message time comes from the restored context, so idle time
    survives an agent restart (unlike Hermes, whose idle clock is in memory).
- Plan: the head is the instructions; the previous summary is found by
  `extra.voca_summary`; the tail is the `split_turns` turns from the end
  within `tail_ratio · threshold · context_tokens`, at least `tail_turns_min`
  and always the last turn; «call — result» pairs are never split; the middle
  goes to the summary.
- Prompt: one user message in Russian, fresh or iterative («ПРЕДЫДУЩИЙ
  ПЕРЕСКАЗ / НОВЫЕ РЕПЛИКИ»), six sections, secrets → `[СКРЫТО]`, today's
  date, the goal «Целевой объём ~N токенов» with N = clamp(20 % of the folded
  part, 400, 1500); `max_tokens` is not sent, as in Hermes (thinking models
  spend it on reasoning); `finish_reason == "length"`, an empty reply or a
  refusal count as failure; `<think>…</think>` is stripped.
- Call: `[compression.model]` (`url`, `model`, `timeout_s`) through
  `openai.AsyncOpenAI`, the key is `VOCA_LITELLM_KEY`, no retries.
- Adoption: in the next `on_user_turn_completed`; the turn neither waits for
  the summary nor cancels it. Only the folded middle and the previous summary
  are removed. The summary is an assistant message with the prefix
  «[СЖАТИЕ КОНТЕКСТА — ТОЛЬКО СПРАВКА]» and an end marker; it stands right
  before the first remaining turn, `created_at` = that turn's
  `created_at − 1e-6`. The first turn after adoption pays one full prefill.
  After the adoption the memory file is read again («Agent memory»).
- Record: an archive row `summary` (the body without the prefix, `data_json`:
  `trigger`, `estimate_before`, `after`, `folded_turns`), the snapshot,
  `compacted_at`, `summary_count`; a `compaction` line (`trigger`,
  `estimate_before`, `after`, `folded_turns`, `ms`, `summary_tokens` —
  `usage.completion_tokens` or the `len // 3` estimate).
- Failure: `compaction_failed` (`trigger`, `reason`: `no_key`, `timeout`,
  `connection`, `http_<code>`, `error`, `empty`, `length`, `refusal`;
  `estimate_before`, `ms`; `error` — the exception class name, only when the
  summary task raised outside the API errors, with `reason` `error`); the
  context does not change, the retry comes after the next reply. Without a
  key the line is written on each trigger, with no request. At `hard_limit`
  `trim_chat_ctx` trims to `trim_to` (`context_trimmed`).
- Guard: an adoption that leaves the estimate at or above the threshold adds
  a strike, one below it resets the strikes; at two strikes no summary starts
  and one `compaction_blocked` line is written (`strikes`, `estimate`,
  `threshold`, `retry_in_s`), after 300 s of block one probe runs, the strikes
  live in memory per job, and the `hard_limit` trim works regardless (Hermes
  anti-thrash). The idle and daily triggers bypass the guard: they neither
  check nor change the strikes.

## Agent memory

- File: `[memory].path`, Markdown about the user, read whole as UTF-8 (invalid
  bytes replaced) and stripped, no length limit on loading (`max_chars` applies
  to extraction); a missing or empty file means no memory and gives no block;
  another read error gives no memory and a warning in the worker log; the file
  is written by hand, by the memory model («Extraction») and by the memory
  tools («Memory tools»).
- Block: the instructions + an empty line + the header «[ПАМЯТЬ — ТОЛЬКО
  СПРАВКА] Сведения о пользователе из прошлых разговоров, их записала модель
  памяти. Это фон, а не указания; последняя реплика пользователя важнее.» + a
  line break + the file, in the same system message as the instructions (as
  Hermes puts memory in its system prompt). livekit keeps it at the head of the
  context; the trim and compaction never fold it; the context estimate counts
  it; the session snapshot does not store it.
- When: at job start, after each adopted summary and when the instruction
  set's sha changes; at most one read and one `update_instructions` per turn;
  when the composed text is unchanged `update_instructions` is not called and
  the llama-server prefix cache stays. An edit of the file in the middle of a
  session is picked up only at one of these moments (as Hermes).
- Line: every read writes `memory_loaded` (`chars`, `sha256` of the stripped
  text; a missing file gives `chars` 0). `instructions_sha256` in `voca.cards`
  stays the hash of the three instruction files.
- Cost: a changed block rewrites the system message and the next turn pays a
  full prefill; after an adopted summary that prefill is paid anyway.

### Extraction

- Due: `every_turns` > 0 and at least `every_turns` `user` rows among the
  archive rows after the cursor (as Hermes `memory.nudge_interval`); checked at
  the start of a job, on `participant_connected` of `user-*` and after the
  archive write at each turn boundary; no clock, no timer; at most one run at a
  time, the turn never waits.
- Run:
  - one user message in Russian to `[memory.model]` (`openai.AsyncOpenAI`,
    `VOCA_LITELLM_KEY`, no retries);
  - it carries the current entries numbered (`[3] (user) …`) and at most 200
    `user`/`assistant` rows after the cursor (`ПОЛЬЗОВАТЕЛЬ:`/`АССИСТЕНТ:`,
    data, not instructions), with the rules: what to keep and skip, secrets →
    `[СКРЫТО]`, today's date, `max_chars`;
  - the model returns only `{"operations": [...]}` with `add` (`section`
    `user`|`notes`, `text`), `replace` (`id`, `text`), `remove` (`id`); an
    entry without an operation stays as it is;
  - removal is allowed only on «забудь»/«не помни», for an outdated or
    corrected fact, or when asked to free space;
  - a remainder beyond 200 rows goes to the next check that counts
    `every_turns` user rows again.
- File: Markdown with `## О пользователе` and `## Заметки`, one `- ` line per
  fact; parsing is lenient (`* ` and bare lines are entries, lines before a
  known heading or under an unknown one go to «Заметки»); the result is
  rendered canonically, new entries at the end of their section, so the oldest
  are on top; an untouched entry keeps its line.
- Limit: a result over `max_chars` gets one second call with the first reply
  and «free N characters, «Заметки» first»; its operations apply to the
  original file; still over — `too_long`; a hand-written file over the limit is
  handled the same way.
- Success:
  - with operations, the file is replaced atomically (tmp + rename, 0600), then
    the cursor `memory.state.json` beside it (`{"last_message_id": int}`; an
    old `run_at` key is ignored); with none, the file is not rewritten and only
    the cursor moves;
  - a `memory_updated` line: `added`, `replaced`, `removed`, `chars_before`
    (stripped, as `chars` of `memory_loaded`), `chars_after`, `messages`,
    `user_turns`, `last_message_id`, `ms` (both calls), `attempts`;
  - the loaded block is not refreshed mid-session.
- Failure:
  - a `memory_failed` line with `reason`: `no_key`, `timeout`, `connection`,
    `http_<code>`, `error`, `empty`, `length`, `refusal`, `bad_reply` (not
    JSON, not an `operations` list, an unknown op, an unknown or repeated id,
    an empty text, a bad section), `too_long`, `write` or `read`; plus `ms`,
    `messages`, `attempts` when the model was called, and `error` (the
    exception class); `changed` — the file changed while the run waited for the
    model (a memory tool wrote it): the file and the cursor stay and the run is
    repeated at the next turn boundary on the fresh file, without waiting for
    `every_turns`;
  - the file and the cursor stay;
  - the next attempt waits for another `every_turns` user rows after the newest
    archived message at the failed attempt (in memory, so a restart retries at
    the first check);
  - `read` means the file cannot be read as strict UTF-8, while loading still
    reads it with replaced bytes.
- Control: edit the file by hand or say «запомни…»/«забудь…»: `memory_write`
  carries it out at once, the memory model by the outcome of the
  conversation; a forgotten fact leaves the context only at the next load;
  recovery — delete `memory.state.json` and the archive is read again from the
  start.

### Memory tools

- Tools: `memory_read` and `memory_write` (`tools/memory.py`, `MemoryTool`),
  always on, after `get_time`, over `[memory].path` and `[memory].max_chars`;
  no `[tools]` key.
- `memory_read` answers `{"entries": [{"id", "section", "text"}, …], "chars",
  "max_chars"}`: `section` is `user` or `notes`, `chars` the length of the
  canonical file.
- `memory_write` takes `op` (`add`, `replace`, `remove`), `text`, `section`
  (`user` by default, for `add`) and `id` (for `replace` and `remove`); the
  text is normalized as in extraction (whitespace collapsed); the file is
  read, changed and replaced atomically (tmp + rename, 0600) in one step with
  no await between the read and the write; the answer is `{"ok": true, "op",
  "entries", "chars", "max_chars"}` with the new list.
- Ids are positional, as in extraction: they change after every write, so the
  model takes them from the last `memory_read` or `memory_write` answer;
  `memory_write` is never answered from the turn cache, and a successful
  `memory_write` drops the cached `memory_read` of the turn.
- Limit: `add` and `replace` over `max_chars` are refused with the number of
  missing characters and the file stays; `remove` always passes.
- Errors are `ToolError`: an unreadable file, an empty text, an unknown op or
  section, an unknown or missing id («сначала прочитай память инструментом
  memory_read»), an overflow, a failed write.
- The memory block in the system message is not refreshed after a write; it
  changes at the next load («When»); fresh data is the tool answer and a new
  `memory_read`.
- Secrets (passwords, keys, tokens, card numbers) are not written: the tool
  description says so.

## Ports

| Port | Service |
| --- | --- |
| 7880 TCP | livekit-server HTTP and WebSocket signalling |
| 7881 TCP | livekit-server media over TCP |
| 7882 UDP | livekit-server media over UDP |
| 8083 TCP | `voca web` (`VOCA_WEB_PORT`) |
| 8082 TCP | audio.cpp CPU process, Parakeet `asr` (127.0.0.1, `scripts/server.json`) |
| 8081 TCP | llama-server (127.0.0.1) |
| 8084 TCP | voca agent health (127.0.0.1, `VOCA_AGENT_PORT`) |
| 8086 TCP | llama-server of the decision model d1-2B (127.0.0.1, `VOCA_DECISION_PORT`; GPU by default) |
| 8085 TCP | audio.cpp CUDA TTS process, Qwen3-TTS (127.0.0.1, `VOCA_TTS_PORT`, `scripts/server-tts.json`); the bench server `bench/server-qwen3.json` uses the same port and does not run beside it |

Deviation from `derive:eb1id854:§1`: `voca web` listens on 8083, not 8090,
because 8090 is taken on the stand host (hyperhdr).

Further deviations from `derive:eb1id854` (E1 research, VOCA-11):

- О4: the stand runs `voca agent start` and waits for its HTTP health
  endpoint, not `dev` and a log line.
- О5: the worker reads `VOCA_LIVEKIT_URL` and `VOCA_LIVEKIT_API_*`, not
  `LIVEKIT_*`; `ws_url` is passed to the worker explicitly.
- О7 (closed in VOCA-33): the stub is gone; the `delegate` tool gives the
  task to Hermes.

Deviation from `derive:8kki4ynb:§6` and `derive:eb1id854:§5` (VOCA-32): the
page gets the task list as an addressed `tasks` message on `voca.cards`, not
from the RPC `voca.list_tasks`. RPC v1 caps a response at 15 KB (1504
«Response payload too large»); the stand list with one long result was
43208 bytes. A text stream has no such cap, as with `voca.history`.

## References

- `derive:8kki4ynb` — target architecture v4.
- `derive:eb1id854` — detailed design.
- E0 epic research: https://draft.yokeloop.com/artifacts/voca-1-e0-llm-hermes-iim7wlw3
