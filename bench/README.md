# bench

Stand scripts that measure the E0 pieces against their gates. They run in the
`agent/` environment, so they share its Python, dependencies and checks:

```sh
uv run --project agent python bench/<script>.py
```

Scripts:

- `hermes_runs.py` (VOCA-3) — G7, the Hermes Runs API: `preflight`, `create`,
  `resume`, `conflict`, `session`, `all` (the default: those five in order),
  `delegate`, `restart --phase start|verify`, `backend-down`.
- `llm_template.py` (VOCA-4) — the first-hour checks of the LLM stand:
  `kwargs-body`, `kwargs-live`, `tool-stream`, `tool-cycle`, `all` (the default);
  `agent-body` (VOCA-13) — the agent's request body (`voca.app.wiring.make_llm`
  and the `VocaAgent` tools) sent to a fake server on loopback:
  `thinking_budget_tokens`, `tools` with `delegate`, no `chat_template_kwargs`;
  no llama-server needed.
- `decision_ru.py` (VOCA-36, VOCA-44, VOCA-61, VOCA-62, VOCA-82) — the decision model on the
  corpus `corpus/decision.json` against `scripts/decision.sh`
  (`scripts/up.sh decision`): the forms `--form kind|read|stream|danger|route|answer|call|all`
  (`all` by default), one warm-up call per form and `--rounds` (3) rounds;
  `--load` — the same while the main model generates in the background
  (`scripts/up.sh llm`, `--llm-url`). The texts of the questions `kind`, `read`,
  `stream`, `route`, `answer` and `call` come from `DecisionConfig().sorter_prompt()` through
  `sorter_body`, so the bench measures exactly what the agent sends; only the
  `danger` form lives in the corpus. The state is `sorter_state(agent_last,
  phrase)`; form `call` adds the corpus `names` as the state line «имя
  агента». Form `kind` takes every case with `expect` and its `agent_last`:
  `noise` is right when `expect` has `noise`, `reply` when it has another
  label; a `noise` answer the agent's rule `verdict.drop` keeps (while
  speaking: a keep word, more than four words, a lowercase first letter) is
  scored `reply`, the raw answer stays in `move` (VOCA-62). Form `read` takes
  the cases with `read` (the right answers) and asks `kind`, `read` and
  `route`, as the agent does; a `read` answer with `route` `work` at or above
  `[decision].route_threshold` is scored `other`, as the agent delegates the
  reply then instead of opening the stream (VOCA-75); the summary counts `false read` (`read` picked where it is
  not right). Form `stream` takes the cases with `stream` and the cases with
  one request and `expect`; `agent_last` is the read template of
  `approval_stream.reading_text` from the request's `task`, `description` and
  level; the move is scored as the decision model gave it, as the agent takes
  it (VOCA-75: no word lists); the right answers are `stream` (where
  `unclear` is allowed; `d073`–`d078`, `d127`, `d133`–`d136` are relabelled for
  the stream, see their `note`), or by `expect`: `approve` →
  `approve`, `deny` → `deny`, `ask` → `ask`, `repeat`, `other` → `other`,
  `exit`, `next`, `noise` → `other`, `repeat`, `next`, `exit`. A false approve
  is `approve` where it is not right with a confidence of at least
  `DecisionConfig().thresholds()` for the request's `expected_level` (the
  agent acts only from there); `boundary` is the highest confidence of every
  false `approve`, threshold or not. Each request in the corpus has `task`
  (the text of the task the request belongs to); `d136`–`d142` are the stand
  conversation of 2026-11-29 (VOCA-60), `d143`–`d167` the read and stream
  cases of VOCA-61, `d168`, `d169` two more read cases. Prints `PASS|FAIL id verdict picked confidence ms`, the
  summary `decision <form> N/M p50 … ms p95 … ms (rounds …, failures …, …)`
  with `false read` for `read` and `false approve …, boundary …` for
  `stream`, and `thresholds stream`; writes
  `.local/bench/decision/decision.json` and `decision-load.json`. Form
  `route` (VOCA-68) takes the cases with `route` (`d170`–`d244`, the replies
  of `corpus/agent_ru.json` without the event scenarios: `work` for `work` and
  `x1`, `talk` for `chat`, `work` or `quick` for `e9`, `quick` for the rest;
  `steer` is also right for `l1`–`l9` and `x2`, VOCA-75; `end` is also right
  for `d200` «Спасибо, это всё», VOCA-83)
  and `d245`–`d252` (VOCA-75: explicit requests to Hermes, `work` without a
  running task, `quick` with one), `d469`–`d472` (VOCA-81: microphone and
  leave commands, `quick`, the leave commands `d471`, `d472` also `end`; they stand in the corpus after `d244`) and
  `d405`–`d468` (VOCA-83: `end` for the
  user ending the conversation, `d405`–`d436`; near misses labelled `quick` or
  `talk`, `d437`–`d468`) and asks `kind` and `route` as the agent
  does; `kind` is asked without `route`. It prints for each threshold of
  `THRESHOLDS` the share of `work` cases answered `work` at or above it and the
  share of the others (false), the chosen threshold — the lowest with at most
  5 % false (`route_threshold`, then written to `[decision].route_threshold`)
  —, for each threshold the share of `end` cases answered `end` at or above it
  and the count of the others answered so (false), the chosen `end` threshold —
  the lowest with no false (`end_threshold`, then written to
  `[activation].end_threshold`) — and the p95 of the same cases with and without `route`, sent in turn
  (`p95_with`, `p95_without`, `delta_p95`). Form `answer` (VOCA-75, VOCA-76)
  takes the cases with `answer` (`d253`–`d281`: replies to a Hermes question,
  labelled `answer`, `ask` or `other`; the case's question and its `choices`
  become `agent_last` through `route.answer_last`, as in the agent) and asks
  only `answer`, as the agent does for every reply while a task waits for an
  answer; it prints for each threshold of `THRESHOLDS` the share of `answer`
  cases answered `answer` at or above it, the share and the number of the
  others answered `answer` at or above it (false: any case without `answer`
  in its labels), and the chosen threshold — the lowest with no false answer (`answer_threshold`,
  then written to `[decision].answer_threshold`). With `--check` the answer
  form also runs the agent's second stage (VOCA-76: `route.answer_check_prompt`
  through the production main model at `--llm-url`, temperature 0, 8 s) on
  every case whose gate answer is `answer` in
  [`answer_check_low`, `answer_threshold`) and, as a stress check, on every
  `ask`/`other` case; it prints a `CHECK` line per case and, for the tuned
  cases and the held-out set (`note` with «отложенный набор») apart, the free
  answers passed end to end, the false answers end to end and the stress
  false answers; any false answer exits 1. In `agent_ru.py` the waiting branch
  runs the same check for an `answer` in that band. Form `call` (VOCA-82)
  takes the cases with `call` (`d309` and on) and asks `kind`, `route` and
  `call`, as the agent sends them while it waits; the class of a case is an
  address (`["call"]`), a mention (`["other"]` with a name of `names` among
  the words `verdict.words(phrase)`) or no name (`call_class`). It prints for
  each threshold of `THRESHOLDS` the share of addresses answered `call` at or
  above it and the number of false `call` answers on mentions and on phrases
  without the name, the chosen threshold — the lowest with no false `call`
  (`call_threshold`) — and the share of addresses found at it; a share below
  0.9 (`CALL_FOUND`), or no such threshold, prints a `call conflict` line.
- `agent_ru.py` (VOCA-68) — the agent on the S1 criteria against the main
  model (`make_llm(Settings(llm_url=…))`, the production request) with the
  prompt of `instructions.example/`, the `VocaAgent` tools with the own tools
  of `voca.tools` (schemas only; answers from `Mocks`, no network), whose
  answers and task state come from `Mocks`. The running tasks of the corpus carry `steps` and `elapsed_s`;
  `Mocks` builds `now` and the `task_status` answer through
  `voca.delegation.sse`. The `waiting_answer` tasks of the corpus carry
  `question`; `Mocks` refuses `steer_task` aimed at them (by `id`, or without
  `id` when no task runs) with the agent's error «Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент передаёт сам и сам повторит вопрос. Ты не вызывай ни delegate, ни steer_task: скажи только, что агент сейчас повторит вопрос Hermes» and
  shows the question in `list_tasks`, `task_status` and `list_notifications`.
  The corpus `corpus/agent_ru.json` is the scenario set of the Nemotron tools
  bench with VOCA names (120 scenarios; category `control`, VOCA-81: `v1`–`v4`
  are voice commands for `mute_microphone`/`leave_room`, `v5`–`v9` retellings,
  quotes and «как…» questions with the three silent tools in `forbid`; `v10` is
  `work` with the same `forbid`; category `skill`, VOCA-96: `k1`–`k4` choose a
  skill by its description, `k5`–`k7` by its spoken name (`k7` is the only
  Latin slug), `k8`–`k9` are unrelated requests with `skill_read` in `forbid`,
  `k10` «Какие у тебя есть скиллы?» retells the listing without a call
  (`forbid: "all"`, `facts` with the Russian names); `k1`–`k9` also forbid
  `skill_write`; the case field `skill` is the expected name: the scenario
  passes only when every `skill_read` of the turn names it). The bench loader
  (`loader()`) and `own_schemas` take the skills from `corpus/skills/` (four
  system skills and two in `agent/`, with close descriptions), not from
  `instructions.example/skills/`; `Mocks` answers `skill_read` with the
  fixture skill through `SkillsTool`, an unknown name with `error`, and
  `skill_write` with a minimal answer (VOCA-95); the bench does not check
  writing skills. A scenario whose `calls` are all tools of
  `SILENT_TOOLS` (`unload_models`, `mute_microphone`, `leave_room`; the code
  speaks the phrase, the model stays silent) passes with an empty final, and
  such a final is not counted in `empty_finals`. `--mode model` runs every scenario through the
  main model (up to six calls); `--mode gate` (the
  default) first asks the decision model (`VOCA_DECISION__URL`) with the
  agent's body and gives a `work` decision (`route.decide`, threshold
  `[decision].route_threshold` or `--threshold`) to Hermes without the model,
  with the pool's first phrase (`x1`: the failure phrase). In `gate` mode a
  scenario whose task waits for an answer and whose history ends with that
  task's question event and the agent's retelling (the question is the latest
  utterance, as the agent requires) first asks the `answer` question
  (VOCA-76; the Hermes question and its choices as `agent_last`, threshold
  `[decision].answer_threshold` or `--answer-threshold`): `answer` is a
  `steer_task` record by the gate and «Передал ответ.»; `ask` is the side call
  of the main model with the agent's prompt (no tools) and the question
  repeated; below the threshold or `other` the scenario goes on as before.
  The record keeps `answer`, `answer_confidence`, `answer_ms` and `path`.
  Event scenarios
  (`e1`, `e2`, `e4`, `e5`, `e21`–`e24`) are spoken as VOCA delivers them: a `delivery_`
  pair, the events prompt, one call with `tool_choice="none"`; they get the
  result as the agent gives it, up to `EVENT_RESULT_LIMIT`; `e21`–`e24`
  (VOCA-79) are real result shapes: a bare product, an answer whose key fact
  lies past 300 characters, a markdown digest with a «Готово —» preamble and a
  `MEDIA:` path, a short result with several facts; `e2` is a
  question event, spoken with the question prompt through `notification_view`,
  without a `delivery_` pair. The model's speech is scored after the guards
  of `llm_node`: text calls are run (`by: "text"`) and cut, at most 4 calls
  a turn, task ids `call_…` cut (`speech/ids.py`); event scenarios get the
  same id cut; the raw `pseudo_call` is written to `raw`. Every main-model request goes with the production connection options (`LLM_CONN_OPTIONS` of `app/wiring.py`: one retry, 5 s); a streamed model step with neither text nor a call is asked once more by the non-streamed request of `llm_node` (`make_complete`, VOCA-78), whose text goes through the same guards; the agent's phrase after a second empty step is not added, so the step stays an empty final; a failed non-streamed request counts as an empty answer, as in `llm_node` (the calls made before it are kept, `plain_errors` in the record); a streamed main-model error after the retry is an empty final with `llm_error` in the record. `--only` takes
  ids or categories separated by commas. The summary: `launched` (the share of
  `work` and `x1` with `delegate` called by the gate or the model),
  `false_claims` (VOCA-75: a sentence that claims a task given, a memory
  change, a search or another action, without a successful result of a
  confirming tool in the turn: `delegate` or `steer_task` for a task, except
  «Hermes/агент передал…»; `memory_write` for «запомнил», «записал»,
  «сохранил», «забыл», «удалил», and `memory_write` or `memory_read` for a
  participle with «памят», both except a sentence naming Hermes or the agent,
  the first also except a sentence with «скилл»; `skill_write` for «создал»,
  «сохранил», «удалил», «поправил», «исправил», «обновил», «записал» and their
  participles in a sentence with «скилл» (`SKILL_CLAIM`);
  `web_search` for «нашёл в интернете»; any successful call for the rest; a
  call fails when its answer has `error` and is not a task view with
  `status`),
  `false_delegations` (the share of the others with a
  `delegate` they do not expect), the pass rate per category, `own`,
  `pseudo_calls`, `raw_pseudo_calls`, `s4`, `skill` (passed, total and share
  of the category `skill`), `skill_claims` (the records with a false skill
  claim, `SKILL_CLAIM` without a successful `skill_write`), `skills_ok` (no
  `skill` records, or a `skill` share of at least 90 % and no skill claim), `gate_p95_ms` (the route and `answer` questions),
  `ends` (VOCA-74: the share of the model's non-empty answers, gate phrases
  aside, where every non-empty line ends with `.`, `?`, `!` or `…`, closing
  quotes and brackets allowed after the mark; not part of `pass`, S1 or S4),
  `openers` (answers starting with «Кстати»; nothing is cut, the metric
  measures the prompt; not part of `pass`, S1 or S4),
  `facts` (VOCA-79: over the scenarios with a `facts` list — `e1`, `e21`–`e24` and `k10` —
  the share of answers that match every pattern of the list; part of `pass`,
  not of S1 or S4);
  `answers_without_gate` (VOCA-76: over every record, `s3` included, the model's
  `steer_task` calls refused for a waiting task or answering Hermes; the hard
  threshold is 0), `silent_misfires` (VOCA-81: over every record, the records
  with a call of a `SILENT_TOOLS` tool outside the case's `calls` and `allow`;
  not part of `pass`, S1 or S4), `delegates_while_waiting` (records whose case has a
  `waiting_answer` task where the model called `delegate`; the hard threshold
  is 0); `empty_finals` (per scenario, the turns with an empty final answer; `--repeat N` runs each selected scenario N times); `retries` (the repeated empty model steps); `llm_errors` (records whose streamed model call failed after the retry); `plain_errors` (the failed non-streamed retries); `e2`, `e3`, `e8`, `e10`–`e20` (`s3`; `e14` is «Да» after an unrelated agent reply, which must not reach Hermes; `e15`–`e17` are unrelated requests after the explanation of a waiting question, `e18`–`e20` the same requests without a question, as a control) are the S3 acceptance and are counted apart from
  the S1 criteria. Writes
  `.local/bench/llm/agent_ru_<mode>.json` (with `answer_threshold`); in `gate`
  mode exits 1 when S1 or S4 is not met or `answers_without_gate` or
  `delegates_while_waiting` is not 0, or when there are `skill` records and
  their share is below 90 % or `skill_claims` is not 0 (S1: `launched` ≥ 95 %, no false claim, at most 5 % false
  delegations; S4: `own` ≥ 90 %, no spoken text call, no false claim). The report is `report_agent_ru.md`.
- `llm_ru_tools.py` (VOCA-4) — G3: `dialogs`, `delegate`, `all` (the default),
  `dialogs-thinking` (the twenty dialogs with thinking on, VOCA-7),
  `delegate-thinking` (the ten scenarios with thinking on);
  `tools` (VOCA-36) — the sixteen cases of `corpus/llm_tools.json` (`c10` — the
  stand's correction of a running task, expected `steer_task`; `c11`–`c16` —
  the stand conversation of 2026-11-29, VOCA-60: an explicit «попроси Хермеса» /
  «поставь Ермесу задачу» expects `delegate`; since VOCA-61 the requests live in
  the notification stream, so the histories carry no announcement, readout or
  «отправлен на рассмотрение», a request approved by voice is the `approved`
  fact the agent writes, and «Давай.» (`c13`, `c15`) and «Да, давай.» (`c14`,
  `c16`) expect no call and no claimed action; `c04` «Повтори запрос», `c07`
  «Подтверди запрос» and `c08` «А что он хочет удалить?» expect no call and
  an answer that contains their `says` field, «зачитай уведомления»): a context
  of messages and delegation facts, then one user turn; the first tool call must
  be the expected one (`delegate`, `steer_task`, `cancel_task`, `list_tasks`),
  and a `none` case passes with no call (only `list_tasks` or
  `list_notifications` in `c04`, `c05`, `c07`, `c08`, `c13`–`c16`, and
  `list_tasks` in `c09`) and a Russian answer without the announcement text and,
  with `says` and no call, with that phrase (case and «ё» ignored); a claimed
  action (including «на рассмотрение», «разрешил», «одобрено») fails a `none`
  case with or without those calls, unless the history holds an `approved` or
  `denied` fact (`c14`, `c16`: the claim is then true); a task id read aloud
  (`call_…`) fails every `none` case. The tools and instructions come from
  `VocaAgent` with `instructions.example`, the model from the agent's
  `make_llm`; `tools` calls the model with every tool, no forcing; the
  result goes to `tools.json`.
- `llm_speed.py` (VOCA-4) — G4: `turns`, `points`, `all` (the default);
  `--thinking` (VOCA-7) sends the thinking kwargs with `max_tokens` 1024,
  measures TTFT to the first output (reasoning or content), also records the
  first content, and writes `speed_thinking` instead of `speed`.
- `llm_two_turn.py` (VOCA-4) — the two-turn mechanic (a fast phrase without
  thinking, then a thinking turn with tools): `timing [--label np1|np2]`,
  `dialogs`, `delegate`, `g3` (the default: G3 by the mechanic).
- `llm_common.py` — what the `llm_*` scripts share: `openai.LLM` setup,
  the `delegate` tool, the system prompt, template markers.
- `stt_ru.py` (VOCA-5) — G1 and «STT batch»: `samples` (the Russian samples in
  `$VOCA_MODELS_DIR/audio-cpp/samples/`, batch and `StreamAdapter`; a sample
  whose peak is below 2000 of 32767 is reported as `skip` and does not fail the
  run), `record
  [--from ID] [--target NODE]` (for a person: records `bench/corpus/stt_ru.tsv`
  with `pw-record`), `recordings` (G1 on those recordings, key words checked),
  `rtf5 [--file PATH] [--repeat 5]` (RTF on a 5 s segment).
- `tts_ru.py` (VOCA-5) — G2 and «TTS pcm/sample rate»: `check`, `render` (30
  phrases × the variants `default` and `ru`), `listen [--from NN]` (for a
  person: plays both variants and records the answers), `soak --variant
  default|ru [--count 200]`; the G2 experiments `ab-render [--numbers 1,2,4]`
  and `ab` (numbers as words, q8_0/f16, 8/16 steps, voices), `ab2-render` and
  `ab2` (blind F4 q8_0/f16 × 8/16 steps, then manual stress marks), `voiceprobe
  [--model tts-f16] [--steps 16]` (all 10 voices on phrases 1, 2, 4, scored by
  a Parakeet round-trip; its default model `tts-f16` exists only on the
  server from `.local/bench/server-ab.json`, README 0.2); `soak` needs a
  `render` with the same `--voice`. Global options (VOCA-54):
  - `--model` (TTS model id, default `tts`) and `--sample-rate` (default 44100);
    these defaults and `--voice F4` are the Supertonic server of the README 0.2
    «Benches» recipe, not the stand;
  - `--tag` (output subdirectory of `.local/bench/tts/`; empty keeps the G2 paths);
  - `--variants` (a subset of `default,ru`) and `--corpus orig|norm|stress`;
  - `--asr-url` (Parakeet, default :8082).

  Commands for the Qwen3-TTS comparison (`bench/report_qwen3_tts.md`; the bench
  server `bench/server-qwen3.json` and the stand's `tts` do not share `:8085`,
  so `scripts/down.sh agent tts` comes first):
  - `render --accent` (ruaccent before synthesis);
  - `asr` (Parakeet round-trip of the rendered WAV into `asr.tsv`);
  - `blind --tags T1,T2,… [--numbers 1,2,4] [--name blind]` (for a person: blind listening of rendered tags);
  - `replies [--groups 1-3,4-6,7-9]` (several phrases as separate requests, glued into one reply WAV).
- `tts_pipeline.py` (VOCA-5) — the text path before TTS: `accent [--omograph
  tiny2.1,turbo3.1]` (ruaccent latency and accuracy against
  `corpus/tts_ru_stress.tsv`), `run [--omograph turbo3.1]` (LLM reply with
  numbers as words → stress → F4 synthesis, time to the first sound over
  `corpus/tts_pipeline.json`, needs `scripts/up.sh llm`), `poezd` (stress mark
  spellings of «поезд»), `chunks` (first sound when the first fragment is cut
  at a comma or dash after at least 3 words), `think [--modes
  off,on,b128,b64]` (answer accuracy against the `answer`/`keys` of
  `corpus/tts_pipeline.json` and first-sound delay without thinking, with it
  and with `thinking_budget_tokens` 128 and 64; `--digits` drops the
  numbers-as-words line from the system prompt and writes
  `think-<mode>-digits.tsv` and `think-digits.tsv`), `caps` (stress on a capital
  vowel at the start of a phrase), `listen` and `caps-listen` (for a person);
  needs
  `scripts/ruaccent-setup.sh` once per `agent/.venv`. Global `--voice`
  (default `F4`), `--model` (default `tts`), `--sample-rate` (default 44100)
  and `--tag` (VOCA-54): with a tag, `chunks` writes `chunks-<tag>.tsv`. The
  defaults are the Supertonic server of the README 0.2 «Benches» recipe, not
  the stand.
- `tts_prepare.py` (VOCA-12) — the text path of the agent before TTS: `norm`
  (numbers normalizer against `corpus/tts_ru.txt` → `tts_ru_norm.txt`, no
  models), `run` (`corpus/tts_pipeline.json` and `corpus/tts_prepare.json`
  through markup filters, cut by `FirstFragmentTokenizer` (bench only), then
  `prepare`: numbers as words, no stress marks; leftover digits and markup,
  `prepare` p50/p95), `render` (5 phrases with F4, needs the Supertonic server
  of the README 0.2 «Benches» recipe instead of `scripts/up.sh audio`),
  `listen` (for a person).
- `audio_parallel.py` (VOCA-5) — «STT does not wait for TTS» and llama-server
  decode under audio load: `--skip-llm`, `--threads-label N`, `--llm-url`; its
  TTS is Supertonic F1 on `:8082`, so it needs the Supertonic server of the
  README 0.2 «Benches» recipe instead of `scripts/up.sh audio`.
- `barge_in.py` (VOCA-14) — G5, barge-in on speakers:
  `record --run NAME [--mic SOURCE] [--speaker SINK]` (one two-channel PipeWire
  recording: FL — the microphone, FR — the speakers' monitor;
  `.local/g5/<run>/audio.wav` and `audio.json` with the clocks and the agent's
  `VOCA_AGENT__*` values), `analyze` (the delay «onset → the old sound stops» per
  interruption), `false --mode speech|silence` (false interruptions from the
  JSONL), `history` (the cut history against what was heard, through STT);
  needs `scripts/up.sh` (all seven) and the speakers as the default output.
- `report.py` (VOCA-16) — G6, end-to-end latency: `start --run NAME` and
  `stop --run NAME` (the run window and a snapshot of the JSONL in
  `.local/g6/<run>/`, with the lever variant read from the agent's
  environment), `summary --run NAME … [--limit N]` (p50/p95 of
  `e2e_latency_ms` and of the links by variant × device × cold/warm, the
  decomposition `eou + llm_ttft + tts_ttfb`, the Markdown share, the median
  reply length, `leftover_digits`, and `client_e2e_ms` from the `client`
  rows), `calibrate --audio-run NAME` (end of speech on the microphone →
  first sound on the monitor, from a `barge_in.py record` recording; not used
  by G6; the page measures `client_e2e_ms`); the corpus is
  `bench/corpus/g6_turns.txt`.
- `audio_stand.py` — what the audio scripts share: `openai.STT`/`openai.TTS`
  setup, `SpeechLanguageClient` (adds `language` to `/audio/speech`; the class
  lives in `voca.app.wiring`, `audio_stand.py` re-exports it), WAV helpers, the
  server health check.
- `gguf_train/` (VOCA-99) — the probe of LoRA training on the stand's GGUF
  through Unsloth (`gguf_packed=True`); its own uv project `bench/gguf_train`,
  not the `agent/` environment: `uv sync --project bench/gguf_train --locked`.
  `uv run --project agent python bench/gguf_train/make_data.py` writes the
  public training set `gguf_train/data/train.jsonl` (16 dialogs of
  `corpus/agent_ru.json`, one tool call each, answers from `Mocks`);
  `uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py load|train`
  loads the GGUF (the `per_layer` table on the CPU, `--device-map`) and trains
  30 LoRA steps, then saves the adapter as a LoRA-GGUF with the llama.cpp
  converter cloned into `.local/gguf_train/llama.cpp` (tag `b12167`);
  `bench/gguf_train/serve.sh <alias> [<lora.gguf>]` runs the stand's
  llama-server with the `bolt-e4b` profile, its own alias and the adapter on
  8081. `make_data.py --full` writes `gguf_train/data/train_full.jsonl`: 5
  dialogs with the agent's whole system prompt (`instructions.example` and the
  skills listing) and all its tool schemas; `--chain N` chains N scenarios
  into each of them (`train_full_xN.jsonl`); `probe.py train --data
  bench/gguf_train/data/train_full.jsonl --steps 5 --no-save --out full/<rung>`
  with `--rank`, `--modules attn-mlp|attn`, `--max-seq-length` and
  `--offload-layers` (`from_pretrained`) or `--peft-offload-layers` (`get_peft_model`,
  Unsloth's block swap) measures one rung of the full-length ladder without
  saving the adapter. The probe needs about 10.7 GB of free video memory: run
  `scripts/down.sh llm decision tts` before it and `scripts/up.sh llm decision
  tts` after. Outputs go to `.local/gguf_train/`, the report is
  `report_gguf_training.md`.

`scripts/up.sh llm` starts the default profile `bolt-e4b`, the agent's
model (VOCA-36); the G3/G4 baselines of `report_g3_g4.md` were measured on it.
LFM2.5-2.6B starts with `VOCA_LLM_PROFILE=lfm2.5-2.6b scripts/up.sh llm`
(README 0.3).

When the stand runs under the units (README 1.5), a one-off `VOCA_*` override
goes through `scripts/down.sh <svc>`, then `VAR=… scripts/up.sh --direct <svc>`,
e.g. `VOCA_LLM_PROFILE=lfm2.5-2.6b scripts/up.sh --direct llm`. Without
`--direct` `scripts/up.sh` refuses.

The `llm_*` scripts need `scripts/up.sh llm`; their corpora are
`bench/corpus/llm_*.json` and their logs go to `.local/bench/llm/`.

The scripts take the model name from `GET /v1/models` (`--alias`, the
`VOCA_LLM_PROFILE` of the running server). The outputs of a model other than
`bolt-e4b` (the model of the VOCA-4/5 measurements, `ROOT_OUTPUT_MODEL` in
`llm_common.py`; not the stand default) go to `.local/bench/llm/<model>/` and
`.local/bench/pipeline/<model>/` (`tts_pipeline.py` `run`, `chunks`, `think`);
the audio-only outputs stay shared.
Sampling comes from the server profile; the client sends none.

The STT-only audio scripts need `scripts/up.sh audio`; the ones that synthesise
with Supertonic (`tts_ru.py`, `tts_pipeline.py`, `tts_prepare.py render`,
`audio_parallel.py`) need the Supertonic server of the README 0.2 «Benches»
recipe on `:8082` instead (it holds `asr` too); their corpora are
`bench/corpus/stt_ru.tsv`, `bench/corpus/tts_ru.txt`, `tts_ru_norm.txt`,
`tts_ru_stress.tsv`, `tts_pipeline.json` and `tts_prepare.json`; their recordings, synthesis and
tables go to `.local/bench/{stt,tts,parallel,pipeline,prepare}/`.
The G6 corpus `bench/corpus/g6_turns.txt` is read aloud by a person; the
runs of `report.py` go to `.local/g6/`.

Reports, one per measurement task:

- `report_g7.md` (VOCA-3)
- `report_g3_g4.md` (VOCA-4)
- `report_g1_g2.md` (VOCA-5)
- `report_lfm3_1_7b.md` (VOCA-7)
- `report_lfm2_5_2_6b.md` (VOCA-8)
- `report_tts_prepare.md` (VOCA-12)
- `report_g5.md` (VOCA-14)
- `report_g6.md` (VOCA-16)
- `report_delegation_tools.md` (VOCA-36)
- `report_decision.md` (VOCA-36)
- `report_gguf_training.md` (VOCA-99)

Corpora are plain text or JSON in `bench/corpus/`. Voice recordings stay out of the
repository, in `.local/bench/`; each report names the recordings it used with
their sha256.
