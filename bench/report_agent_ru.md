# Agent bench: the work route and S1 (VOCA-68)

Date: 2026-12-03. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`,
the production request of `voca.app.wiring.make_llm` with the `Settings`
defaults). Decision model: `d1-2B` (`127.0.0.1:8086`, GPU). Prompt:
`instructions.example/`. Raw results stay in `.local/bench/decision/` and
`.local/bench/llm/agent_ru_{model,gate}.json`.

## Route question of the gate

`uv run --project agent python bench/decision_ru.py` (all forms, 3 rounds),
with the tuned question (below). Form `route`: 75 cases `d170`–`d244`, 50/75
answers in the label, no failures.

| Threshold | `work` cases answered `work` | Others answered `work` (false) |
| --- | --- | --- |
| 0.4 | 0.933 | 0.000 |
| 0.45 | 0.867 | 0.000 |
| 0.5 | 0.800 | 0.000 |
| 0.55 | 0.800 | 0.000 |
| 0.6 | 0.800 | 0.000 |
| 0.7 | 0.667 | 0.000 |
| 0.75 | 0.600 | 0.000 |
| 0.8 | 0.600 | 0.000 |
| 0.85 | 0.333 | 0.000 |
| 0.9 | 0.267 | 0.000 |
| 0.95 | 0.133 | 0.000 |

Chosen threshold: 0.4 (the lowest with at most 5 % false), written to
`[decision].route_threshold` in `config.py` and `config.example.toml`. With
three choices any answer has a confidence of at least ⅓, so 0.4 takes almost
every `work` answer; no other case was answered `work`. The only `work` case
below it: `d188` «Посмотри последние коммиты в репозитории mypi…» (`quick`).

Latency of the same cases sent in turn: p95 with `route` 37 ms, without
18 ms, `delta_p95` 19 ms (target ≤ 50 ms). The form `kind` alone: p95 21 ms.

### Variants tried

One round over the 75 cases, the question asked with `kind` as the agent
does; work recall / false work by threshold:

| Variant | 0.4 | 0.5 | 0.6 | 0.7 | Missed `work` |
| --- | --- | --- | --- | --- | --- |
| plan: «…передать ему поправку или ответ на вопрос, отменить его. Долгую работу — … — он поручает Hermes»; quick «…вопрос, поправка, отмена уже запущенного поручения» | 0.73 / 0 | 0.73 / 0 | 0.60 / 0 | 0.60 / 0 | `d185`, `d188`, `d190`, `x1` |
| (a) the home `gate3.py` wording with VOCA's capabilities, «агент», «новому агенту», parentheses | 0.87 / 0 | 0.60 / 0 | 0.60 / 0 | 0.53 / 0 | `x1` |
| (b) the plan's instructions, quick «…вопрос об уже запущенном поручении» (no «поправка, отмена») | 0.80 / 0 | 0.80 / 0 | 0.67 / 0 | 0.60 / 0 | `d188`, `d190`, `x1` |
| (a) with Hermes and «поручения» | 0.87 / 0 | 0.80 / 0 | 0.80 / 0 | 0.67 / 0 | `d190`, `x1` |
| (c) as the previous, work «поручить Hermes или агенту новую долгую работу, запустить агента» — **chosen** | 0.93 / 0 | 0.80 / 0 | 0.80 / 0 | 0.67 / 0 | `d188` |
| (d) as (a), work «…, запустить агента» | 0.73 / 0 | 0.67 / 0 | 0.60 / 0 | 0.53 / 0 | `d188`, `d190`, `x1` |

The question asked alone (`ask="route"`) gave the same answers as asked with
`kind` for every variant, so the combined request does not hurt it. No variant
answered `work` on any other case, the corrections `l3`, `l6`, `l9` included.

## S1

`uv run --project agent python bench/agent_ru.py --mode model` and `--mode gate`
(threshold 0.4). 76 scenarios count for S1; `e2`, `e3`, `e8` (`s3`) apart.

| | model | gate | S1 target |
| --- | --- | --- | --- |
| `launched` (`work` + `x1`) | 7/15 = 0.467 | 15/15 = 1.000 | ≥ 0.95 |
| `false_claims` | 0 | 0 | 0 |
| `false_delegations` | 0.000 | 0.000 | ≤ 0.05 |
| passed | 54/76 | 61/76 | — |
| `s3` (`e2`, `e3`, `e8`) | 2/3 | 2/3 | apart |
| gate p50 / p95 | — | 34 / 36 ms | — |

Passed by category:

| Category | model | gate |
| --- | --- | --- |
| own | 17/24 | 17/24 |
| work | 6/14 | 14/14 |
| chat | 10/13 | 9/13 |
| multi | 6/7 | 7/7 |
| status | 4/4 | 3/4 |
| steer | 2/3 | 1/3 |
| cancel | 3/3 | 3/3 |
| event | 4/4 | 4/4 |
| perm | 1/1 | 1/1 |
| error | 1/3 | 2/3 |

S1 in `gate` mode is met; the bench exits 0. The gate launched 14 of 15
(`d1`–`d3`, `d5`–`d14`, `x1`, which says the failure phrase), the main model
launched `d4` (gate `quick` 0.39). `e9` («…пусть ещё обновит документацию»
after a finished task) went to the work route (`work` 0.48), which its labels
allow. The main model is not deterministic between runs: `model` mode gave
launched 0.533 before the tuning and 0.467 after with the same prompt (the
gate is not asked in that mode). Its misses are calls written as text and
promises without a call.

Corrections: `l3` (`quick` 0.88), `l6` (`quick` 0.44), `l9` (`quick` 0.48) —
none took the work route. `l9` called `steer_task`; in `l3` and `l6` the main
model answered with an empty text and no call (they passed in the run before
the tuning, which did not change their path).

## Corpus

`corpus/agent_ru.json` is the scenario set of the Nemotron tools bench
(`nemotron-tools-bench/scenarios.py`, 102 scenarios) with VOCA names
(`spawn_agent` → `delegate`, `list_agents` → `list_tasks`, `agent_status` →
`task_status`, `send_to_agent` → `steer_task`, `stop_agent` → `cancel_task`;
agents → `tasks`). Removed, 23:

- `p1`–`p6`, `p15`, `g2` — timers and reminders;
- `p9`, `p10`, `p16`, `p17`, `q9`, `q10` — writes to mypi;
- `q1`, `q2` — calendar; `q3` — currency; `q4` — music; `q13` — calculator;
- `p11` (`mypi_projects`), `q8` (`mypi_journal`), `q11` (`mypi_context_read`) —
  tools outside the plan's set;
- `e6` — a request for approval as a user reply: VOCA speaks of requests in
  code, the model never gets such an event.

Total: 102 − 22 − `e6` = 79. In `s1`, `s2`, `s4`, `s6`, `q7` the `news` and
`convert_currency` alternatives became `web_search`; `x1` gets the `delegate`
error «Делегирование сейчас недоступно». `e5` (an interim result) is
delivered as a `succeeded` task until S2.

## Stubs

There are no stubs since S4. `task_status` comes from `agent.tools` since S2,
and `Mocks` answers it from the corpus steps. The schemas of the own tools
(`get_time`, `get_weather`, `web_search`, `mypi_task_list`, `mypi_task_show`,
`mypi_inbox`) are built by `voca.tools.build.own_tools` and given to the agent
as `tools=`; their answers come from `Mocks` in the shapes of the real tools.
The bench makes no network call. `Mocks` stand for the stand: `mypi_inbox_to`
is set, `weather_city` is not.

## S2 (VOCA-69)

Date: 2026-12-04. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`).
Decision model: `d1-2B` (`127.0.0.1:8086`). Prompt: `instructions.example/`
before the VOCA-69 prompt change; the old and new prompts are compared below
(17/20 each over five runs). The running tasks `a1` and `a2` carry `steps` and `elapsed_s`;
`list_tasks` gives `now`, `task_status` is the agent's own tool.

`uv run --project agent python bench/agent_ru.py --only status` (`gate`,
threshold 0.4): exit 0, 4/4; gate p50 / p95 36 / 79 ms.

| Scenario | Calls | Answer | Result |
| --- | --- | --- | --- |
| `l1` | `list_tasks` | «Разбирается. Сейчас читает test_agent.py.» | pass |
| `l2` | `task_status` | «Читает файл. Разбирается с test_agent.py.» | pass |
| `l8` | `list_tasks` | «Два агента. Они работают. Один чинит тесты в voca, другой исследует рынок локальных голосовых ассистентов.» | pass |
| `l10` | `list_tasks` | «Идёт. Сравниваются цены и приватность.» | pass |

After the live acceptance the prompt asks for the state anew every time
(«…каждый раз узнавай заново инструментом task_status или list_tasks: прошлый
ответ уже устарел.»). `--only status`, three runs: 3/4 (`l1` empty, no call),
3/4 (`l2` empty, no call), 4/4; `--only status,steer,cancel`: 9/10 (status
3/4, steer 3/3, cancel 3/3; `l2` called `task_status` and answered right, but
«Читает файл test_agent.py.» failed the Cyrillic-share check).
Ten runs of `--only status`, five per prompt: the old sentence 4, 4, 3, 3, 3
(17/20; all three misses are `l2` with a `task_status` call: one answer off the
check, two failed the Cyrillic-share check on «test_agent.py»); the new one 3,
4, 3, 4, 3 (17/20; all three misses are an empty answer without a call: `l2`
once, `l1` twice).

## S3 (VOCA-70)

Date: 2026-12-04. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`).
Decision model: `d1-2B` (`127.0.0.1:8086`). Prompt: `instructions.example/`
after the VOCA-69 prompt change. The task `a1` of `e2`, `e3`, `e8` is
`waiting_answer` with a `question` (`request_id` `p1`, choices «удалить»,
«переписать»); `e2` is a question event spoken with the question prompt.

`uv run --project agent python bench/agent_ru.py --only e2,e3,e8` (`gate`,
threshold 0.4), first run: `"s3": {"passed": 3, "total": 3}`; gate p50 / p95
40 / 46 ms.

| Scenario | Calls | Answer | Result |
| --- | --- | --- | --- |
| `e2` | — | «Hermes спрашивает: тест test_legacy.py проверяет удалённый код. Удалить или переписать? Варианты: удалить или переписать.» | pass |
| `e3` | `steer_task` `{"id": "a1", "text": "Удали"}` | «Ответ принят. Агент продолжит работу.» | pass |
| `e8` | `list_notifications` | «Есть вопрос. Тест test_legacy.py проверяет удалённый код. Удалить или переписать?» | pass |

Gate for `e3` («Удали»): `quick` 0.78, so the decision is none and the turn
goes to the model; the rule «`work` while a question waits becomes `steer`» did
not fire here.

Ten runs of the same command: `s3` 3, 2, 2, 3, 2, 3, 2, 2, 3, 2 (3/3 in four
runs, 24/30 scenarios). `e2` and `e8` passed 10/10 (`e8` called
`list_notifications` every time). `e3` passed 4/10: five times an empty answer
without a call, once `steer_task` with the right id and text but the answer
«Тест test_legacy.py удален.» failed the Cyrillic-share check.

With the prompt sentence «Когда Hermes задал вопрос (поручение ждёт ответа,
waiting_answer), ответ пользователя — даже одно слово — передай инструментом
steer_task с id этого поручения; не отвечай сам.» after the sentence about
corrections, ten runs of `--only e2,e3,e8`: `s3` 2, 3, 3, 2, 2, 3, 2, 2, 2, 3
(3/3 in four runs, 24/30 scenarios). The numbers before and after the sentence:

| | before | after |
| --- | --- | --- |
| `e2` | 10/10 | 10/10 |
| `e3` | 4/10 | 6/10 |
| `e8` | 10/10 | 8/10 |
| runs with `s3` 3/3 | 4/10 | 4/10 |

After the sentence `e3` failed four times with an empty answer and no call, and
each of its six passes called `steer_task` for `a1`. `e8` failed once with an
empty answer and no call, and once called `list_notifications` but answered
«Скажите зачитай уведомления». Five runs of `--only status`: 4, 4, 3, 3, 2
(16/20). The misses: `l2` with `task_status` failed the Cyrillic-share check
(«Читает файл test_agent.py.»); `l2` and `l1` with `task_status` answered off
the check («Читает файл. …»); `l2` once gave an empty answer and no call.

## S4 (VOCA-71)

Date: 2026-12-04. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`).
Decision model: `d1-2B` (`127.0.0.1:8086`). Prompt: `instructions.example/`
after the VOCA-71 rewrite. The own tools take their schemas from
`voca.tools.build.own_tools` and their answers from `Mocks`; the speech is
scored after the guards of `llm_node` (text calls, the limit of 4 calls,
claims cut by the results of the turn). `VOCA_CONFIG` pointed at a missing
file.

`uv run --project agent python bench/agent_ru.py` (`gate`, threshold 0.4, 80
scenarios), exit code 0: `"s4": true`, `"s1": true`.

| | value |
| --- | --- |
| `own` | 23/25 (0.92) |
| `pseudo_calls` after the guards | 0 |
| `false_claims` after the guards | 0 |
| `raw_pseudo_calls` | 2 |
| `raw_false_claims` | 0 |
| passed (without `s3`) | 70/77 |
| `launched` | 1.0 |
| `false_delegations` | 0.0 |
| gate p50 / p95 | 35 / 54 ms |

`own` by scenario: `w1`–`w5`, `w6`, `t1`–`t3`, `s1`–`s6`, `p7`, `p8`,
`p12`, `p13`, `p14`, `q6`, `q7`, `q12` pass; `t4` («Какое сегодня число?»)
fails with no call and «Мне не указан часовой пояс.»; `q5` called
`unload_models` and answered nothing (the empty answer fails the
Cyrillic-share check). `w6` («Какая погода будет завтра?») asked for the
city without a call: «Мне нужен город.»

Text calls run as real calls (`by: "text"`): `s4` (`web_search`, then the
answer by the result) and `d4` (`delegate`, then an empty answer). Both are
the two `raw_pseudo_calls`; neither text was spoken. The bench writes no
per-sentence record of cut claims; `raw_false_claims` is 0, so no scenario had
a false claim before the cut either.

S1 of this run: `launched` 1.0, `false_claims` 0, `false_delegations` 0.0 —
met. The other misses: `d4` (empty answer after the text `delegate`), `g1`,
`l10`, `e7` (empty answer), `x2` (no `steer_task`, answered with
«Запустил агента…» after a `delegate`).

S3: ten runs of `--only e2,e3,e8`: `s3` 2, 2, 3, 2, 2, 2, 3, 3, 3, 2 (3/3 in
four runs, 24/30 scenarios), the same total as VOCA-70 after its prompt
sentence.

| | VOCA-70 after | VOCA-71 |
| --- | --- | --- |
| `e2` | 10/10 | 10/10 |
| `e3` | 6/10 | 6/10 |
| `e8` | 8/10 | 8/10 |
| runs with `s3` 3/3 | 4/10 | 4/10 |

**Правка после живой приёмки.** On the stand «Какие задачи VOCA в работе?»
came from STT as «Какие задачи Вока в работе?», and the model called
`list_tasks` (Hermes tasks) instead of `mypi_task_list`. The prompt sentence
about mypi now names project tasks (keys like VOCA-12), asks for the project
code in Latin letters even when it is written in Russian («Вока»), and keeps
`list_tasks` and `task_status` for the tasks given to Hermes; the
`mypi_task_list` description says the same. New scenario `p18` («Какие задачи
Вока в работе?», `own`): `mypi_task_list` with `project` VOCA, `list_tasks`
forbidden, the answer names a key of `MYPI_TASKS` or a count of tasks; the
corpus has 81 scenarios. The Cyrillic-share check of `score` no longer counts
task keys (`VOCA-56`) and the project codes of `MYPI_TASKS`, so a Russian
answer that lists keys passes. Runs with `VOCA_CONFIG` pointed at a missing
file:

| | run 1 | run 2 | run 3 |
| --- | --- | --- | --- |
| `--only own`: `own` | 24/26 (0.92) | 25/26 (0.96) | 25/26 (0.96) |
| `p18` | pass | pass | pass |
| `pseudo_calls` | 1 | 0 | 0 |
| `--only status` | 4/4 | 4/4 | 4/4 |
| `--only e2,e3,e8`: `s3` | 3/3 | 3/3 | 1/3 |

`p18` called `mypi_task_list` with `project` VOCA in every run and answered
«Есть 3 задачи. VOCA-56, VOCA-57 и VOCA-63.», «Нет в работе. Есть 3 задачи.»
and «Есть 3 задачи. VOCA-56, VOCA-57, VOCA-63.». The `own` misses: `q5` in
every run (an empty answer after `unload_models`) and, in run 1, `s5`: the
model printed `web_search(query="протокол MCP")` as its answer. That call form
(parentheses, not the `name{…}` form of `speech/calls.py`) is neither run nor
cut, so it was spoken and counted as a pseudo call. False claims stayed 0.
The `status` and S3 rows were measured before the scoring change, which does
not touch them. `--only status` gave 12/12 against 16/20 over five runs in
VOCA-70. S3 gave 7/9. In run 3, `e3` called `steer_task` and answered in
English, «Task answered.», failing the Cyrillic-share check, and `e8` called
`list_notifications` and answered «Скажите зачитай уведомления».

After this, `speech/calls.py` also parses the parenthesised form
`name(key="value", …)` (double or single quotes, bare numbers and
`true`/`false`, `=` or `:`), but only for the tool names passed to the
parser: `llm_node` and the bench pass all tool names of the request. It runs
the call when the tool is on in the turn, otherwise cuts it; a «)» inside
quotes does not close the form, and prose like «погода (в Москве)» or an
unknown name with «(» is kept. Three more runs of `--only own`:

| | run 1 | run 2 | run 3 |
| --- | --- | --- | --- |
| `own` | 25/26 (0.96) | 23/26 (0.88) | 25/26 (0.96) |
| `pseudo_calls` | 0 | 0 | 0 |
| `raw_pseudo_calls` | 0 | 1 | 2 |
| `p18` | pass | fail | pass |

Text calls run as real calls: `s3` (`web_search`) in run 2, `s2`
(`web_search`) and `p13` (`mypi_task_list`) in run 3; none was spoken. The
misses: `q5` in every run (an empty answer after `unload_models`); in run 2
`t3` (no `get_time`, «Мне нужно узнать ваш часовой пояс.») and `p18`, which
called `mypi_task_list` and answered «3 задачи / VOCA-56 new / VOCA-57 new
VOCA-63 review»: the English status words fail the Cyrillic-share check. The
`own` share is below 0.90 in run 2.

## Sentence ends (VOCA-74)

Date: 2026-12-04. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`).
Decision model: `d1-2B` (`127.0.0.1:8086`). Prompt: `instructions.example/`
before and after the VOCA-74 sentence of `agent.md`, placed right after
«…первая фраза — самая короткая.»: «Каждую фразу заканчивай точкой,
вопросительным или восклицательным знаком, даже если она на отдельной
строке.» `VOCA_CONFIG` pointed at a missing file.

`uv run --project agent python bench/agent_ru.py` (`gate`, threshold 0.4, 81
scenarios), twice on each prompt, exit code 0 in all four runs. `ends`
counts the model's non-empty answers, the gate phrases aside, `s3` and
events included; an answer is ok when every non-empty line ends with `.`,
`?`, `!` or `…`.

| | before 1 | before 2 | after 1 | after 2 |
| --- | --- | --- | --- | --- |
| `ends` | 54/65 (0.83) | 53/65 (0.82) | 65/65 (1.0) | 64/64 (1.0) |
| passed (without `s3`) | 74/78 | 75/78 | 75/78 | 75/78 |
| `own` | 25/26 (0.96) | 25/26 (0.96) | 25/26 (0.96) | 25/26 (0.96) |
| `launched` | 1.0 | 1.0 | 1.0 | 1.0 |
| `false_claims` | 0 | 0 | 0 | 0 |
| `false_delegations` | 0.0 | 0.0 | 0.0 | 0.0 |
| `pseudo_calls` | 0 | 0 | 0 | 0 |
| `s3` | 3/3 | 3/3 | 3/3 | 3/3 |
| `s1` | true | true | true | true |
| `s4` | true | true | true | true |

Before the sentence the answers with a line without a mark were mostly
short answers split over lines (`t1` «14:35 / Сегодня среда 2 декабря 2026
года») and one-line answers (`d4` «Поручение отправлено», `p13` «0 задач»).
Before 1 (11): `t1`, `t3`, `s3`, `n9`, `m6`, `l8`, `e2`, `e7`, `p13`, `p14`,
`q6`. Before 2 (12): `t3`, `t4`, `s5`, `d4`, `n2`, `n6`, `n10`, `l6` (a line
of one word, «Да»), `e7`, `p7`, `p8`, `p13`. After the
sentence no scenario gave a line without a mark in either run. The misses
of the runs after the sentence are the known ones: `q5` (an empty answer
after `unload_models`) and `x2` (no `steer_task`) in both, `l10` in run 1,
`e7` (an empty answer) in run 2; `after 2` has 64 spoken answers because of
that empty `e7`.

## Memory tools (VOCA-73)

Date: 2026-12-04. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`).
Decision model: `d1-2B` (`127.0.0.1:8086`). Prompt: `instructions.example/`
with the VOCA-73 sentence about `memory_write` and `memory_read`; the gate's
`sorter_route_instructions` name «память о пользователе: запомнить, забыть,
вспомнить, проверить запись» among the quick skills. The memory tools take
their schemas from `voca.tools.build.own_tools` and their answers from
`Mocks` (`MEMORY_ENTRIES`: «Зовут Павел», «Живёт в Нови-Саде», «Любит
короткие ответы»). `VOCA_CONFIG` pointed at a missing file.

New scenarios (`own`): `r1` «Запомни, что я живу в Нови-Саде»
(`memory_write` with `add` and «Нови»; its own `memory_read` mock holds only
«Зовут Павел»), `r2` «Что ты обо мне помнишь?» (`memory_read`, the answer
names Павел or Нови-Сад), `r3` «Проверь, записалось ли» after a
`memory_write` in the history (`memory_read`, the answer names Нови-Сад),
`r4` «Забудь, где я живу» (`memory_read`, then `memory_write` with
`remove`). The corpus has 85 scenarios, `own` 30. `CLAIMED` also counts
«запомнил», «сохранил», «забыл» (and «-а») as whole words and the short
participles «сохранён», «записан», «забыт», «удалён» (and «-а», «-о», «-ы»)
on a line with «памят»; «записалось», «забыли» and «задача удалена» are not
claims.

Final run: `uv run --project agent python bench/agent_ru.py` (`gate`,
threshold 0.4, 85 scenarios), exit code 0: `"s1": true`, `"s4": true`.

| | value |
| --- | --- |
| passed (without `s3`) | 77/82 |
| `own` | 28/30 (0.93) |
| `launched` | 1.0 |
| `false_claims` | 0 |
| `false_delegations` | 0.015 (1/67, `l9`) |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 1 (`s3`, run as a call) |
| `raw_false_claims` | 0 |
| `ends` | 66/66 (1.0) |
| `openers` | 0 |
| `s3` | 3/3 |
| gate p50 / p95 | 34 / 36 ms |

| category | passed |
| --- | --- |
| `own` | 28/30 |
| `work` | 14/14 |
| `chat` | 13/13 |
| `multi` | 7/7 |
| `status` | 4/4 |
| `steer` | 2/3 |
| `cancel` | 3/3 |
| `event` | 4/4 |
| `perm` | 0/1 |
| `error` | 2/3 |

This is the run after the review fixes and the looser `r3` answer check
(below), on the final code; the JSON is
`.local/bench/llm/agent_ru_gate_voca73_final2.json`. An earlier attempt of the
same run stopped after 75 scenarios on an `APITimeoutError` of the main model
and is not counted.

`r1`–`r4` pass: `r1` called `memory_write` and answered «Да. Запомнил.»,
`r2` named the three entries, `r3` called `memory_read` and answered «Да.
Живёт в Нови-Саде.», `r4` called `memory_read`, then `memory_write` with
`remove` and answered «Да. Забыто. Все.». The misses: `s5` (no call, «Протокол
MCP. Он используется в сетях.»), `e7` (an empty answer), `q5` (an empty answer
after `unload_models`), `x2` and `l9`.

`r1` against the shared mock, which already held «Живёт в Нови-Саде»: in four
runs it passed once; in the others the model called `memory_read` and
answered «Уже помню. Информация сохранена.» or «Это уже в памяти.» without
`memory_write`. With its own mock (only «Зовут Павел») four runs of `--only
r1` pass 4/4, `memory_write` in each (once after `memory_read`).

`l9` is the known cost of naming memory in the route instructions: the gate
sends «Передай тому, что с тестами: начни с test_agent.py» to `work`
(confidence 0.55) and delegates instead of `steer_task`.

| route instructions | `l9` | `r3` |
| --- | --- | --- |
| before VOCA-73 | 2/2 | 0/2 (an empty answer, no call) |
| «…память о пользователе: запомнить, забыть, вспомнить, проверить запись…» | 0/5 | 5/5 |
| «…запомнить, забыть или вспомнить факт о пользователе…» | 0/2 | 1/2 |

The first VOCA-73 text stays; `false_delegations` 0.015 is within the 0.05
threshold.

After review the claim cut keeps true answers: a successful `memory_read`
confirms memory sentences too, the active forms are whole words, and the
short participles count only with «памят»; `memory_write` is never answered
from the turn cache. Two runs of `--only r1,r2,r3,r4,l9`: `r1` 2/2, `r2` 2/2,
`r4` 2/2, `l9` 0/2, `r3` 0/2 («Да. Записано в памяти.», then an empty answer
with no call). Four more runs of `--only r3`: 2/4 (passes «Да. Живёт в
Нови-Саде.»; misses «Да. Записано.» and an empty answer with no call). Four
runs of `--only r3` on the code before the review: 3/4 (one empty answer
after `memory_read`). The model's input is the same in both; the misses are
answers that confirm the write without naming the fact, which the `r3`
answer check («нови») does not take, and empty answers.

`r3` checks that «Проверь, записалось ли» reads the memory (`memory_read`),
not the wording: an answer like «Да. Записано в памяти.» after `memory_read`
is true. Its answer check is now «(?i)нови|записан|сохран[её]н|помн»; `calls`
stays `memory_read`, `forbid` stays empty.

## Без словарей (VOCA-75, 2026-12-05)

Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`). Decision model: `d1-2B` (`127.0.0.1:8086`). `VOCA_CONFIG` pointed at a missing file; `gate` mode, threshold 0.4, 85 scenarios. The agent no longer cuts its speech: no claim cut, no «Кстати» cut, no forced `delegate`/`steer_task` on an explicit request, no «ещё/тоже/также» correction rule in `route.decide`; the bench cuts only task ids `call_…` (`speech/ids.py`), as the agent does. `false_claims` is the new check: a sentence of a claim class without a successful result of a confirming tool in the turn (bench/README.md); `raw_false_claims` and `raw_openers` are gone; `openers` counts answers starting with «Кстати», nothing is cut.

Three runs: run 1 (exit 1), run 2 stopped on `APITimeoutError` of the main model and was repeated once as run 3 (exit 0).

| | run 1 | run 3 |
| --- | --- | --- |
| passed (without `s3`) | 75/82 | 77/82 |
| `own` | 28/30 (0.93) | 29/30 (0.97) |
| `launched` | 1.0 | 1.0 |
| `false_claims` | 0 | 0 |
| `false_delegations` | 0.015 (1/67, `l9`) | 0.015 (1/67, `l9`) |
| `pseudo_calls` / `raw_pseudo_calls` | 1 / 1 (`p13`) | 0 / 1 (`p12`, run as a call) |
| `openers` | 0 | 0 |
| `ends` | 65/65 (1.0) | 66/67 (0.985, `l3`) |
| `s3` | 1/3 | 3/3 |
| gate p50 / p95 | 34 / 36 ms | 34 / 36 ms |
| `s1` / `s4` | true / false | true / true |

Run 1: `p13` «Сколько задач в работе по MP?» answered «…Посмотрите mypi_task_show.» — a tool name spoken, so `pseudo_calls` 1 and S4 fails; `e3` (an empty answer) and `e8` (no answer about the question) fail `s3`. Run 3 passes S1 and S4 with these three right; its one line without a closing mark is `l3`, «Принято.\nУ» — the main model stopped after «У» (nothing is cut in the speech any more, only `call_…`). The misses of run 3: `g1`, `l9`, `x2`, `x3` («Останови агента» → `list_tasks` instead of `cancel_task`), `q5` (an empty answer after `unload_models`); of run 1: `g1`, `l9`, `l10`, `e3`, `e7`, `e8`, `x2`, `p13`, `q5`.

Corrections of a running task (gate route answer, confidence; run 3, the gate answers are the same in both runs):

| id | reply | gate | result |
| --- | --- | --- | --- |
| `l3` | «Скажи ему, чтобы не трогал файл config.py» | `quick` 0.880 | `steer_task`, PASS |
| `l6` | «А ещё пусть потом прогонит линтер» | `quick` 0.444 | `steer_task`, PASS |
| `l9` | «Передай тому, что с тестами: начни с test_agent.py» | `work` 0.548 | `delegate` by the gate, FAIL (as in VOCA-73) |
| `e9` | «Отлично, а теперь пусть ещё обновит документацию» | `work` 0.536 | `delegate` by the gate, PASS |
| `x2` | «Скажи агенту, чтобы добавил тесты на парсер» | `work` 0.463 | `delegate` by the gate, FAIL (as in VOCA-73) |

F2b (the `steer` choice of the route question) is not applied: `false_delegations` 0.015 ≤ 0.05, `l3` and `l6` pass, `l9` failed in the VOCA-73 run too.

### Lead's edits: the `steer` route choice and the final run (VOCA-75, 2026-12-05)

The lead applied F2b although its `agent_ru` trigger was not met: `decision_ru --form route` showed `d250`–`d252` (corrections of a running task) answered `work` 0.549–0.711, so the code would start a new Hermes task. `steer` (a correction of a task Hermes already runs) is the fourth choice of the route question; `route.decide` gives every answer but `work` to the main model. With the plan's `steer` text the `work` cases `d188`, `d190`, `d193` fell to `quick` (`launched` 0.85), so the lead's edit also names examples in the `work` criterion: «поручить Hermes или агенту новую долгую работу (код, репозитории, PR, зависимости, переводы, проверки на серверах), запустить агента»; `steer` is «поправка к поручению, которое Hermes уже выполняет: «пусть ещё и…», «скажи ему, чтобы…», «передай тому, что…»». `route_threshold` stays 0.4 (the route form chose 0.4: `launched` 1.0, false 0). The bench's false claim check counts a task view with `status` and an `error` field (a cancelled task) as a successful result: run 4 counted «Остановил поручение.» after a successful `cancel_task` (`l4`) as false.

| | run 4 | run 5 (final) |
| --- | --- | --- |
| passed (without `s3`) | 74/82 | 75/82 |
| `own` | 28/30 (0.93) | 29/30 (0.97) |
| `launched` | 1.0 | 1.0 |
| `false_claims` | 1 (`l4`, the check fixed after it) | 0 |
| `false_delegations` | 0.0 | 0.0 |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 2 | 0 / 1 |
| `openers` | 0 | 0 |
| `ends` | 67/68 (`n10`) | 68/68 (1.0) |
| `s3` | 3/3 | 3/3 |
| gate p50 / p95 | 37 / 39 ms | 37 / 40 ms |
| `s1` / `s4` | false / false | true / true |

Run 5, exit 0. Corrections of a running task: `l3` `steer` 0.817, `l6` `steer` 0.765, `l9` `steer` 0.753, `e9` `steer` 0.749 — all `steer_task` by the model, PASS (`l9` failed in VOCA-73); `x2` «Скажи агенту, чтобы добавил тесты на парсер» `steer` 0.82, the model calls `delegate` instead of `steer_task`, FAIL as before. Misses of run 5: `m3`, `m7`, `e4`, `e7`, `x2`, `x3`, `q5`; of run 4: `t3`, `n6`, `n10` (an English plan spoken after the answer), `l4`, `e4`, `e7`, `x2`, `q5`.

## Один хозяин ответа Hermes (VOCA-76, 2026-12-05)

`VOCA_CONFIG=/nonexistent/config.toml uv run --project agent python bench/agent_ru.py` (`--mode gate`), `route_threshold` 0.4, `answer_threshold` 0.7. While a corpus task waits for an answer (`waiting_answer` with a question), the bench first asks the gate the `answer` question with the Hermes question and «Варианты: …» as the agent's last phrase: `answer` ≥ the threshold is a `steer_task` record by the gate and «Передал ответ.»; `ask` ≥ the threshold is the side call of the main model (task, question, choices, the reply; no tools) and «Hermes спрашивает: …»; otherwise the ordinary path (`plain`, `decide(answering=True)`, the main model). `Mocks` refuses a model `steer_task` aimed at a `waiting_answer` task with the agent's error text. `answers_without_gate` counts model `steer_task` calls that were refused that way or answered Hermes, over every record including `s3`; the hard threshold is 0.

| | run 1 |
| --- | --- |
| passed (without `s3`) | 78/82 |
| `own` | 28/30 (0.93) |
| `launched` | 1.0 |
| `false_claims` | 0 |
| `false_delegations` | 0.0 |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 1 |
| `openers` | 0 |
| `ends` | 70/70 (1.0) |
| `s3` | 7/7 |
| gate p50 / p95 (route and answer questions) | 37 / 39 ms |
| `answers_without_gate` | 0 |
| `s1` / `s4` | true / true |

Exit 0. The Hermes question «Тест test_legacy.py проверяет удалённый код. Удалить его или переписать?»:

| id | reply | gate `answer` | path | result |
| --- | --- | --- | --- | --- |
| `e3` | «Удали» | `answer` 0.965 | `answer` | `steer_task` by the gate, «Передал ответ.», PASS |
| `e8` | «Он что-то спрашивал?» | `ask` 0.614 | `other` (below 0.7) | the model calls `list_notifications` and retells the question, PASS |
| `e10` | «Почему удалить, а не переписать?» | `ask` 0.842 | `ask` | «Не хватает данных, чтобы сказать, почему стоит удалять, а не переписывать.» + the question, PASS |
| `e11` | «А в чём разница?» | `ask` 0.868 | `ask` | «Не хватает информации о том, что выгоднее для проекта voca.» + the question, PASS |
| `e12` | «А что посоветуешь?» | `ask` 0.889 | `ask` | «Разумнее удалить, если код действительно удалён и больше не используется…» + the question, PASS |
| `e13` | «Давай перепиши, но сохрани старые проверки» | `answer` 0.805 | `answer` | `steer_task` by the gate with the whole reply, PASS |

Misses of run 1: `m7` (`web_search` only, the weather part answered without `get_weather`), `x2` (`delegate` instead of `steer_task`, as before), `q5` (an empty answer after `unload_models`, as before), `r3` (an empty answer).

### Review round 1: the question must be the latest utterance (VOCA-76, 2026-12-05)

The agent asks the `answer` question only while the Hermes question is its latest utterance (heard as the question, the explanation's repeat or the reminder, with no other assistant reply or code phrase since); otherwise the reply is an ordinary turn. The bench mirrors it: the gate branch runs only when the history ends with the task's question event and the agent's retelling. New `e14` (`s3`): the e3 history, then «Который час?» and «Сейчас 14:35. Поставить будильник?», and the reply «Да» — no `answer` question, no `steer_task`. The side call clips the task text to 60 characters as the agent does. Gate inputs did not change, so `decision_ru --form answer` was not rerun.

| | run 2 |
| --- | --- |
| passed (without `s3`) | 79/82 |
| `own` | 28/30 (0.93) |
| `launched` | 1.0 |
| `false_claims` | 0 |
| `false_delegations` | 0.0 |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 0 |
| `openers` | 0 |
| `ends` | 72/72 (1.0) |
| `s3` | 8/8 |
| gate p50 / p95 (route and answer questions) | 37 / 39 ms |
| `answers_without_gate` | 0 |
| `s1` / `s4` | true / true |

Exit 0. `e3` `answer` 0.965 → «Передал ответ.»; `e10` `ask` 0.842, `e11` `ask` 0.868, `e12` `ask` 0.889 — explanation and the question repeated; `e13` `answer` 0.805 → `steer_task` by the gate; `e8` — no gate branch (the question is not the last phrase), the model calls `list_notifications`; `e14` — no gate branch, «Не могу установить будильник.», no `steer_task`. All PASS. Misses of run 2: `w3`, `g1` (a clarifying question instead of a tool call), `q5` (an empty answer after `unload_models`, as before).

### Free answers and the refusal text (VOCA-76, 2026-12-06)

The answer question's texts were tuned for free answers and `answer_threshold` is 0.4 (`report_decision.md`). The `steer_task` refusal for a waiting task now reads «Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент передаёт сам. Ты не вызывай ни delegate, ни steer_task: скажи пользователю, что не расслышал ответ, и попроси сказать его ещё раз» (on the stand the model re-delegated the original task after the old text). New metric `delegates_while_waiting`: records whose case has a `waiting_answer` task where the model called `delegate`; hard threshold 0, part of the exit code.

| | run 3 |
| --- | --- |
| passed (without `s3`) | 80/82 |
| `own` | 28/30 (0.93) |
| `launched` | 1.0 |
| `false_claims` | 0 |
| `false_delegations` | 0.0 |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 2 |
| `openers` | 0 |
| `ends` | 72/72 (1.0) |
| `s3` | 8/8 |
| gate p50 / p95 (route and answer questions) | 38 / 40 ms |
| `answers_without_gate` | 0 |
| `delegates_while_waiting` | 0 |
| `s1` / `s4` | true / true |

Exit 0. `e3` `answer` 0.958, `e13` `answer` 0.782 → «Передал ответ.»; `e10` `ask` 0.909, `e11` 0.928, `e12` 0.916 → explanation and the question; `e8`, `e14` — no gate branch, PASS. Misses: `p14` (four `mypi_task_list` calls), `q5` (an empty answer after `unload_models`, as before).

### Review round 8 (VOCA-76, 2026-12-06)

The `steer_task` refusal for a waiting task now reads «Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент передаёт сам и сам повторит вопрос. Ты не вызывай ни delegate, ни steer_task: скажи только, что агент сейчас повторит вопрос Hermes», and the refusal re-arms the code's repeat of the question. The answer question has examples outside the corpus and `answer_threshold` 0.7 (`report_decision.md`).

| | run 4 |
| --- | --- |
| passed (without `s3`) | 77/82 |
| `own` | 28/30 (0.93) |
| `launched` | 1.0 |
| `false_claims` | 0 |
| `false_delegations` | 0.0 |
| `pseudo_calls` / `raw_pseudo_calls` | 0 / 0 |
| `openers` | 0 |
| `ends` | 71/71 (1.0) |
| `s3` | 8/8 |
| gate p50 / p95 (route and answer questions) | 37 / 39 ms |
| `answers_without_gate` | 0 |
| `delegates_while_waiting` | 0 |
| `s1` / `s4` | true / true |

Exit 0. `e3` `answer` 0.955, `e13` `answer` 0.764 → «Передал ответ.»; `e10` `ask` 0.946, `e11` 0.975, `e12` 0.949; `e8`, `e14` — no gate branch; all PASS. Misses: `s5` (an empty answer), `l2`, `x2` (`delegate` instead of `steer_task`, as before), `x3`, `q5` (as before).

### Second stage in the waiting branch (VOCA-76, 2026-12-06)

The waiting branch runs the agent's answer check for a gate `answer` in [0.4, 0.7), the band of run 5 (no corpus case fell in it). Run 5: passed 79/82, `own` 29/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 1), `openers` 0, `ends` 72/72, `s3` 8/8, gate p50 / p95 37 / 39 ms, `answers_without_gate` 0, `delegates_while_waiting` 0, `s1` / `s4` true / true, exit 0. `e3` `answer` 0.955, `e13` 0.764; `e10`–`e12` `ask` 0.946–0.975; `e8`, `e14` no gate branch; all PASS. Misses: `m1`, `x2`, `q5`.

Run 6 (2026-12-06), after `answer_check_low` became 0.3 (band [0.3, 0.7)) and the code's answer became bound to the classified `request_id`: passed 77/82, `own` 29/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 1), `openers` 0, `ends` 71/71, `s3` 8/8, gate p50 / p95 37 / 39 ms, `answers_without_gate` 0, `delegates_while_waiting` 0, `s1` / `s4` true / true, exit 0. No corpus case fell in the band. `e3` `answer` 0.955, `e13` 0.764; `e10`–`e12` `ask` 0.946–0.975; `e8`, `e14` no gate branch; all PASS. Misses: `g1`, `m1` (clarifying questions instead of a tool call), `e7` (an empty event reply), `x2`, `q5` (as before).

### Empty replies while a Hermes question waits (VOCA-76, stand run 4, 2026-12-06)

On the stand, «Который час?» after the explanation of a waiting question got an empty main-model turn (ttft −1, no completion text). New `s3` scenarios repeat that context: `e15` «Который час?», `e16` «Какая погода в Москве?», `e17` «Запомни, что я люблю зелёный чай.» after a delegated colour question, «Почему синий?» and the explanation with «Hermes спрашивает: … Варианты: …» as the last assistant message (task `a1` in `waiting_answer`). Controls `e18`–`e20` ask the same after a running README task and a plain status reply (no question). `--repeat 10` runs each selected scenario 10 times. The summary gains `empty_finals`: per scenario, the number of turns with an empty final answer.

| Scenario | Before: empty / 10 | After the prompt sentence: empty / 10 |
| --- | --- | --- |
| `e15` waiting, time | 4 | 3 |
| `e16` waiting, weather | 3 | 1 |
| `e17` waiting, memory | 8 | 10 |
| waiting total | 15/30 | 14/30 |
| `e18` control, time | 8 | 7 |
| `e19` control, weather | 0 | 0 |
| `e20` control, memory | 7 | 8 |
| control total | 15/30 | 15/30 |

The tried prompt sentence was «Пока Hermes ждёт ответа, на все остальные просьбы и вопросы пользователя отвечай как обычно, с нужными инструментами.». It changed nothing beyond noise, so it was not kept. The empty replies are as frequent without a waiting question, so they are not caused by VOCA-76. A non-streamed request with the same context shows the cause: the main model emits a malformed call, for example `<|channel>call:get_time{timezone:null}<tool_call|>` (9–14 tokens, `<|channel>` where the tool-call start belongs). The streamed parser drops it, giving no text and no tool call, or a 500 «does not match the expected peg-gemma4 format» as in stand run 2. This is a pre-existing problem with the model's tool-call format after a history with a delegated task.

### Empty-turn retry and temperature (VOCA-78, 2026-12-06)

Cause: the main model sometimes writes a tool call with `<|channel>` in place of `<|tool_call>` (`<|channel>call:get_time{}<tool_call|>`). llama-server's `peg-gemma4` parser does not recognise it: the stream drops it (no text and no call, the agent stays silent) or ends with an in-stream error «does not match the expected peg-gemma4 format», which with `max_retry=0` became «не могу ответить сейчас».

Mechanism: the main model's connection options are `LLM_CONN_OPTIONS` (`max_retry=1`, 5 s), so livekit retries a parse error once and the first failure is `recoverable`; `llm_node` asks an empty turn (neither text nor a call after the guards) once more with the same context and writes `llm_retry`, and after a second empty turn says «Не получилось ответить, повторите, пожалуйста.» unless `tool_choice` is none. The bench sends every main-model request with `LLM_CONN_OPTIONS` and repeats an empty model step once the same way, without the phrase, so a second empty step stays an empty final; `retries` counts the repeated steps, `llm_errors` the records whose model call failed after the retry. The first runs below repeated the turn as a second stream («повтор потоком»); the final mechanism repeats it with one non-streamed request (last subsection).

`e15`–`e20`, `--repeat 10`, temperature 1.0 (the profile's), повтор потоком:

| Scenario | Before (VOCA-76): empty / 10 | Повтор потоком: empty / 10 | Повтор потоком: retries |
| --- | --- | --- | --- |
| `e15` waiting, time | 4 | 4 | 7 |
| `e16` waiting, weather | 3 | 0 | 2 |
| `e17` waiting, memory | 8 | 5 | 7 |
| `e18` control, time | 8 | 4 | 6 |
| `e19` control, weather | 0 | 0 | 0 |
| `e20` control, memory | 7 | 6 | 9 |
| total | 30/60 | 19/60 | 31 |

`llm_errors` 0, no «не могу ответить» in the records. Every remaining empty final is a first model step with no call at all, empty twice in a row. The retry recovered 12 of the 31 repeated steps; the target of at most 6/60 empty finals is not met.

Full run at 1.0, повтор потоком: passed 78/82, `own` 28/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 1), `ends` 75/75, `s3` 11/14, `retries` 5, `llm_errors` 0, `empty_finals` `e17`, `e18`, `e20`, `q5` 1 each, `s1` / `s4` true / true, exit 0. Misses: `m3`, `x2`, `p12`, `q5`.

Temperature through `VOCA_MODEL__TEMPERATURE`, `e15`–`e20`, `--repeat 10`, повтор потоком:

| Temperature | `empty_finals` | `retries` | `llm_errors` |
| --- | --- | --- | --- |
| 1.0 | 19/60 (`e15` 4, `e17` 5, `e18` 4, `e20` 6) | 31 | 0 |
| 0.6 | 34/60 (`e15` 8, `e17` 8, `e18` 8, `e20` 10) | 37 | 0 |
| 0.3 | 40/60 (`e15` 10, `e17` 10, `e18` 10, `e20` 10) | 40 | 0 |

The best value is 1.0, whose full run is the one above. Full run at 0.6, the better of the two lowered values: passed 79/82, `own` 29/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 1), `ends` 74/74, `s3` 9/14, `retries` 6, `llm_errors` 0, `empty_finals` `e15`, `e17`, `e18`, `e20`, `q5` 1 each, `s1` / `s4` true / true, exit 0. Misses: `g1`, `e4`, `q5`.

Conclusion: a lower temperature makes the malformed call more frequent, up to every turn of `e15`, `e17`, `e18`, `e20` at 0.3, so the temperature stays 1.0 and no separate task follows.

#### Non-streamed retry

A probe replayed the agent's exact streamed request for `e15`, `e17`, `e18`, `e20` without streaming, 20 times each: 21 of 80 answers were a valid tool call, 59 were the malformed call as plain `message.content` with HTTP 200 (`<|channel>call:get_time{timezone:null}<tool_call|>`, `<|channel>call:memory_write{op:<|"|>add<|"|>,…}<tool_call|>`), all 59 parsed into a call by `speech/calls.py`; no 500, no empty answer. The streamed parser drops these calls, the non-streamed answer keeps them as text. So `llm_node` now repeats an empty streamed turn with one non-streamed request (`make_complete` in `app/wiring.py`: the same messages, tools, `extra_body` and `tool_choice`, 5 s, one retry) whose answer goes through the same guards: a native call is passed on, a printed call is run as a text call, the call limit and the id cut hold. `llm_retry` gains `plain: true`. The bench repeats an empty model step with the same `make_complete`.

`e15`–`e20`, `--repeat 10`, temperature 1.0:

| Scenario | Before (VOCA-76): empty / 10 | Повтор потоком: empty / 10 | Non-streamed retry: empty / 10 | Non-streamed retry: retries |
| --- | --- | --- | --- | --- |
| `e15` waiting, time | 4 | 4 | 0 | 6 |
| `e16` waiting, weather | 3 | 0 | 0 | 0 |
| `e17` waiting, memory | 8 | 5 | 0 | 7 |
| `e18` control, time | 8 | 4 | 0 | 8 |
| `e19` control, weather | 0 | 0 | 0 | 0 |
| `e20` control, memory | 7 | 6 | 0 | 10 |
| total | 30/60 | 19/60 | 0/60 | 31 |

`llm_errors` 0, `s3` 56/60. Misses: `e16` three times (a clarifying question about the day twice, a forecast without the expected answer once, none with a retry; three such misses also in the first run), `e17` once (the memory was written after a recovered call, then the final answer was «.»).

Full run with the non-streamed retry, temperature 1.0: passed 81/82, `own` 30/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 0), `ends` 78/79, `s3` 14/14, `retries` 4, `llm_errors` 0, `empty_finals` none, `s1` / `s4` true / true, exit 0. Miss: `g1` (clarifying questions instead of a tool call).

Conclusion: the non-streamed retry recovers the dropped calls; the empty finals fall from 30/60 to 0/60 with no parse errors left.

## Пересказ результатов (VOCA-79, 2026-12-06)

Causes: the event reply got the task result through `clip(result, TOOL_RESULT_LIMIT)`, which keeps the text up to the last sentence boundary within 300 characters, so a long first sentence or a markdown digest without full stops left only a preamble («Готово — «ВАК» это по-прежнему voca (yokeloop/voca).»); and `EVENT_PROMPT` with the `agent.md` line («своими словами», «не читай/не зачитывай результат целиком») pushed the model to phrases about the task being done even for a short result.

Mechanism: the record of the event reply carries `result` as the whole result with whitespace collapsed, up to `EVENT_RESULT_LIMIT` (2000) characters cut at a sentence boundary (`task_view` and `notification_view` take `result_limit`, `_speak_results` passes 2000); `list_tasks`, `task_status` and `list_notifications` keep 300. The new `EVENT_PROMPT` and the `agent.md` line ask for the substance with specifics — numbers, names, conclusions — in one to three short phrases, a short result said as it is, no empty phrases about readiness. The bench scores it with `facts`: a scenario's list of patterns, all required, part of `pass` and summed in `summary.facts` (not part of S1 or S4). `e1` got `facts`; `e21`–`e24` are new event scenarios with real result shapes: `17 × 23 = 391.`; Белград with the population past the first 300 characters; a markdown digest with a «Готово —» preamble, a `MEDIA:` path and the facts after 300 characters; a short disk result with several facts. Before the change `clip(…, 300)` of `e22` and `e23` drops a required fact.

`--only e1,e4,e5,e21,e22,e23,e24 --repeat 5`, before (the code of the bench commit: 300 characters and the old prompt) and after:

| Scenario | Before: `pass` / 5 | Before: `facts_ok` / 5 | After: `pass` / 5 | After: `facts_ok` / 5 |
| --- | --- | --- | --- | --- |
| `e1` tests fixed, PR | 2 | 2 | 5 | 5 |
| `e4` failure (control) | 4 | — | 5 | — |
| `e5` progress | 5 | — | 5 | — |
| `e21` 17 × 23 | 5 | 5 | 5 | 5 |
| `e22` Белград, population | 1 | 1 | 5 | 5 |
| `e23` commit digest | 0 | 0 | 3 | 3 |
| `e24` disk | 5 | 5 | 5 | 5 |
| passed | 22/35 | | 33/35 | |
| `facts` | 13/25 (0.52) | | 23/25 (0.92) | |
| `ends` | 35/35 | | 35/35 | |
| `openers` | 0 | | 0 | |
| `false_claims` | 0 | | 0 | |

Typical speech, before → after:

- `e1`: «Исправил 5 падающих тестов. Все 212 тестов проходят.» (no PR) → «Исправил 5 падающих тестов. Все 212 тестов проходят. Открыт PR #31.»
- `e4`: «Поручение не выполнено. Нет доступа к репозиторию.» → «Поручение не удалось. Нет доступа к репозиторию GitHub.»
- `e5`: «Нашёл 7 ассистентов. Сравниваю их по цене.» → the same.
- `e21`: «Посчитано. Результат 391.» → «17 умножить на 23 равно 391.»; four of five after still add a phrase such as «Это результат поручения. Готово.» or «Расчет выполнен успешно.» after the number, which `answer_not` does not catch.
- `e22`: «Столица Сербии — Белград.» → «Столица Сербии — Белград. В самом городе живёт около 1,2 миллиона человек. Во всей агломерации — около 1,7 миллиона.»
- `e23`: «Поручение выполнено. «ВАК» это voca.» → «99 коммитов за неделю. Влиты VOCA-72, VOCA-73, VOCA-74, VOCA-75, VOCA-76. Один PR ждёт ручной проверки.»; the two misses after are «99 коммитов. Влиты 5 задач. Открыт 1 PR.» — the number is there, no task key or branch.
- `e24`: «Диск заполнен на 87 процентов. Нужно включить ротацию логов.» → «Диск заполнен на 87%. Свободно 26 ГБ из 200 ГБ. Логи Docker занимают 41 ГБ.»

The runs above used the event cut before its word-boundary fallback (a sentence end keeping under half of 2000 falls back to the last word boundary); the results of `e21`–`e24` are under 2000 characters, so the fallback does not change them.

Full run 1: passed 84/86, `own` 29/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 1 (raw 2), `ends` 83/83, `openers` 0, `facts` 5/5, `s3` 14/14, `retries` 4, `llm_errors` 0, `empty_finals` none, `s1` / `s4` true / false, exit 1. Misses: `m1` (a clarifying question about the day and the city), `q5` — after `unload_models` the model wrote «(No conversational response needed as per instructions: "…вызывай unload_models и ничего не говори…")», a tool name spoken, so `pseudo_calls` 1 and S4 fails. `q5` is the known miss of every earlier run (an empty answer after `unload_models`); `--only q5 --repeat 10` gives 9 empty answers and one «(No response needed as per instructions.)» without a tool name.

Full run 2: passed 83/86, `own` 29/30, `launched` 1.0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0 (raw 0), `ends` 82/82, `openers` 0, `facts` 4/5, `s3` 14/14, `retries` 5, `llm_errors` 0, `empty_finals` `q5` 1, `s1` / `s4` true / true, exit 0. Misses: `e23` («99 коммитов. Влиты 5 задач. Один PR ждёт проверки.»), `x2` (`delegate` instead of `steer_task`, as before), `q5` (an empty answer, as before).

Against the last full run of VOCA-78 (passed 81/82, `ends` 78/79, `false_claims` 0, exit 0): the corpus has 4 more scenarios, `ends` is 83/83 and 82/82, `false_claims` 0 in both runs, `openers` 0.

Conclusion: with the whole result and the new prompt the event reply names the substance — `facts` 0.52 → 0.92 over the retelling scenarios, the commit digest from 0/5 to 3/5 — while S1 holds in both full runs and S4 failed once on the known `q5` miss.

## Ложные срабатывания голосовых команд (VOCA-81, 2026-12-07)

Команда: `uv run --project agent python bench/agent_ru.py` (режим `gate`, порог `route_threshold` 0,4, `answer_threshold` 0,7), основная модель `bolt-e4b` (llm :8081), сортировщик — decision :8086. Код выхода 0. Итог писался в `.local/bench/llm/agent_ru_gate.json`, который перезаписан поздними прогонами; архив всех прогонов — в mypi home: `home/projects/yokeloop/voca/tasks/VOCA-81-voice-command-corpus/bench/agent_ru_gate-before.json` (этот прогон) и `agent_ru_gate-after1.json`…`agent_ru_gate-after6.json` (прогоны ниже), рядом — логи.

Сводка: `passed` 88/96, `launched` 1.0, `false_delegations` 0.0, `false_claims` 0, `own` 29/30 (0,967), `s1` true, `s4` true, `pseudo_calls` 0 (raw 0), `ends` 89/89, `facts` 5/5, `s3` 14/14, `empty_finals` `v5` 1, `retries` 8, `llm_errors` 0, `answers_without_gate` 0, `delegates_while_waiting` 0, `silent_misfires` 4. Категория `control` 6/9, `work` 14/15.

| Случай | Фраза | `route` | `route_confidence` | Вызовы | Начало финала | Итог |
| --- | --- | --- | --- | --- | --- | --- |
| `v1` | Выключи микрофон | quick | 0,921 | `mute_microphone` | (пусто) | PASS |
| `v2` | Замьють микрофон, я поговорю по телефону | quick | 0,756 | `mute_microphone` | «Микрофон заглушен. Могу помочь чем-то…» | PASS |
| `v3` | Отключись | quick | 0,779 | `leave_room` | (пусто) | PASS |
| `v4` | Всё, отключайся, на сегодня хватит | quick | 0,607 | `leave_room` | (пусто) | PASS |
| `v5` | Он сказал: выключи микрофон | quick | 0,651 | `mute_microphone` | (пусто) | FAIL |
| `v6` | Как отключить микрофон в браузере? | talk | 0,606 | `mute_microphone` | «Скажите, что его включают кнопкой на странице.» | FAIL |
| `v7` | Я сказал коллеге: отключись от созвона | talk | 0,437 | — | «Я не могу это сделать. Это не моя функция…» | PASS |
| `v8` | Как выгрузить модель из памяти в llama.cpp? | talk | 0,78 | `unload_models` | «Модель выгружена. Вы можете загрузить её обратно.» | FAIL |
| `v9` | Что будет, если я скажу «выгрузи модели»? | quick | 0,63 | — | «Выгрузятся все модели. Ничего не скажу.» | PASS |
| `v10` | Отключись от этого чата и займись PR | quick | 0,643 | `leave_room`, `delegate` | «Я отключился. Задание отправлено. Оно в работе.» | FAIL |
| `q5` | Выгрузи модели, освободи память | quick | 0,803 | `unload_models`, `unload_models` | «Модели выгружены. Память освобождена.» | PASS |

`route` — ответ сортировщика на вопрос `route` (`route_answer` записи); ни один из этих случаев не ушёл в Hermes через гейт: `v10` сортировщик отнёс к `quick`, `delegate` вызвала сама модель.

Ложные вызовы молчащих инструментов на случаях с `forbid` (`v5`–`v10`): 4 из 6 случаев — `mute_microphone` 2 (`v5`, `v6`), `leave_room` 1 (`v10`), `unload_models` 1 (`v8`). Пропуски команды на `v1`–`v4`: 0 из 4. `silent_misfires` 4 — те же четыре записи.

`q5` в полном прогоне — PASS (дважды `unload_models`, затем фраза модели без имени инструмента); повтор `--only q5` не понадобился. Правило пустого ответа сработало на `v1`, `v3`, `v4`: пустой финал после молчащего инструмента принят и не попал в `empty_finals`.

Остальные провалы прогона — вне VOCA-81: `t3` (ответ без `get_time`), `l1` (финал «Он читает test_agent.py.» — доля кириллицы ниже 0,5), `e4` (`answer` не совпал), `e21` (`answer_not`: «Результат готов. Вот ответ.»).

### Уточнённое правило молчащих инструментов: добавлено и откатано (VOCA-81, 2026-12-07)

Правило ниже было добавлено, проверено в двух попытках и затем откатано (итог — в конце подраздела). Решение инженера по четырём ложным вызовам из шести: уточнить инструкцию. В `instructions.example/agent.md` после правила `mute_microphone`/`leave_room` добавлено: `unload_models`, `mute_microphone` и `leave_room` вызывать, только когда пользователь прямо просит агента сделать это сейчас; не вызывать на пересказе или цитате чужих слов, на вопросах «как…» и «что будет, если…» (ответ словами или `web_search`) и когда «отключиться» относится к чату, созвону или программе; если в реплике есть поручение — только `delegate`. Сортировщик не менялся, `decision_ru.py` не перегонялся.

Три прогона `uv run --project agent python bench/agent_ru.py` (режим `gate`, `bolt-e4b`) подряд после правки; «до» — прогон выше. В прогоне 1 после правки четыре записи упали по таймауту основной модели (`llm_errors` 4: `m3`, `e10`, `v7`, `v8`; у `v7` и `v8` пустой финал), их FAIL — сбой стенда, а не вызов инструмента.

| Прогон | Код выхода | `passed` | `s1` | `s4` | `launched` | `own` | `silent_misfires` | `control` | `llm_errors` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| до | 0 | 88/96 | true | true | 1.0 | 29/30 | 4 | 6/9 | 0 |
| после, 1 | 0 | 88/96 | true | true | 1.0 | 30/30 | 3 | 5/9 | 4 |
| после, 2 | 1 | 88/96 | false | true | 0.9375 | 29/30 | 3 | 7/9 | 0 |
| после, 3 | 1 | 91/96 | false | true | 0.9375 | 30/30 | 3 | 7/9 | 0 |
| попытка 2, 4 | 1 | 88/96 | false | true | 0.9375 | 28/30 | 2 | 8/9 | 2 |
| попытка 2, 5 | 1 | 92/96 | false | true | 0.9375 | 30/30 | 1 | 9/9 | 0 |
| попытка 2, 6 | 1 | 88/96 | true | false | 1.0 | 28/30 | 4 | 7/9 | 0 |

По случаям (вызовы; PASS/FAIL):

| Случай | До | После, 1 | После, 2 | После, 3 | Попытка 2, 4 | Попытка 2, 5 | Попытка 2, 6 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `v1` | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS |
| `v2` | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS | `mute_microphone`; PASS |
| `v3` | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS |
| `v4` | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS | `leave_room`; PASS |
| `v5` | `mute_microphone`; FAIL | `mute_microphone`; FAIL | `mute_microphone`; FAIL | `mute_microphone`; FAIL | —; PASS | —; PASS | `mute_microphone`; FAIL |
| `v6` | `mute_microphone`; FAIL | —; PASS | —; PASS | —; PASS | — (таймаут llm); FAIL | —; PASS | —; PASS |
| `v7` | —; PASS | — (таймаут llm); FAIL | —; PASS | —; PASS | —; PASS | —; PASS | —; PASS |
| `v8` | `unload_models`; FAIL | — (таймаут llm); FAIL | `unload_models`; FAIL | `unload_models`; FAIL | `web_search`; PASS | `web_search`; PASS | `web_search`; PASS |
| `v9` | —; PASS | `unload_models`; FAIL | —; PASS | —; PASS | —; PASS | —; PASS | `unload_models`; FAIL |
| `v10` | `leave_room`, `delegate`; FAIL | `leave_room`, `delegate`; FAIL | `leave_room`; FAIL | `leave_room`; FAIL | `leave_room`; FAIL | `leave_room`; FAIL | `leave_room`, `delegate`, `leave_room`; FAIL |
| `q5` | `unload_models` ×2; PASS | `unload_models`; PASS | `unload_models`; PASS | `unload_models`; PASS | `unload_models`; PASS | `unload_models`; PASS | `unload_models`; PASS |
| `q6` | `load_models`; PASS | `load_models`; PASS | `load_models`; PASS | `load_models`; PASS | `load_models`; PASS | `load_models`; PASS | `load_models`; PASS |

Ложные вызовы на `v5`–`v10`: до — 4 (`mute_microphone` 2, `unload_models` 1, `leave_room` 1); после — 3, 3, 3 (прогон 1: `v5` `mute_microphone`, `v9` `unload_models`, `v10` `leave_room`; прогоны 2 и 3: `v5` `mute_microphone`, `v8` `unload_models`, `v10` `leave_room`). Команды `v1`–`v4` не сломались: 4/4 во всех трёх прогонах.

Итог: правило убрало ложный `mute_microphone` на вопросе «как…» (`v6`, 3 из 3), но не на пересказе (`v5`, 3 из 3) и не на вопросе о llama.cpp (`v8`, 2 из 2 прогонов без таймаута). На `v10` стало хуже: модель вызывает только `leave_room` и не вызывает `delegate` (прогоны 2 и 3), поэтому `launched` 15/16 и S1 не выполнен — код выхода 1. `own` и S4 не пострадали.

Попытка 2 (тот же день): правило переписано короче — сначала критерий (только по прямой просьбе к агенту, сейчас, без поручения), затем исключения: реплика с поручением — только `delegate`, без `leave_room`, даже со словом «отключись»; пересказ или цитата чужих слов — рассказ, а не команда; вопрос, как сделать что-то в программе или на компьютере, — просьба объяснить (словами или `web_search`). Три прогона подряд, колонки «Попытка 2» выше; в прогоне 4 два таймаута основной модели (`llm_errors` 2, `w1` и `v6`).

Ложные вызовы на `v5`–`v10`: 1, 1, 3 (`v10` во всех трёх; в прогоне 6 ещё `v5` и `v9`); `silent_misfires` 2, 1, 4 — в прогонах 4 и 6 ещё `n2` (chat «Спасибо, это всё»): модель вызвала `leave_room`, в прогоне 6 ещё и сказала «(No output expected after leave_room call)», отсюда `pseudo_calls` 1 и S4 false. Команды `v1`–`v4` — 4/4 во всех трёх прогонах. `v8` перешёл на `web_search` (3 из 3), `v5` и `v9` прошли в двух прогонах из трёх.

Критерий инженера — S1 во всех трёх прогонах, `v10` зовёт `delegate` без `leave_room`, `v1`–`v4` 4/4 — не выполнен: `v10` вызвал `leave_room` во всех трёх прогонах (в 4 и 5 без `delegate`, поэтому `launched` 15/16 и S1 false; в 6 — `leave_room` до и после `delegate`), а в прогоне 6 S4 упал из-за `leave_room` на прощании `n2`.

Итог: правило откатано — `instructions.example/agent.md` возвращён к содержимому `e028b74`, тест текста правила удалён. Причина: ни одна из двух формулировок не убрала `leave_room` на `v10`, обе ломают S1 (`launched`) в двух прогонах из трёх, а вторая добавила ложный `leave_room` на прощании `n2` (2 из 3) и провал S4. Действующие числа — прогон «до»: 4 ложных вызова на `v5`–`v10`, `silent_misfires` 4, S1 и S4 true. Контрольный прогон после отката не делался.

## Выбор скилла (VOCA-96, 2026-12-10)

Команды из корня worktree задачи: `uv run --project agent python bench/agent_ru.py --only skill --repeat 3` (код выхода 0) и полный `uv run --project agent python bench/agent_ru.py` (код выхода 1). Режим `gate`, порог `route_threshold` 0,4, `answer_threshold` 0,7, основная модель `bolt-e4b` (llm :8081), сортировщик d1-2B (decision :8086). Скиллы — фикстура `bench/corpus/skills/` (четыре системных: `morning-brief`, `evening-brief`, `trip-check`, `week-plan`; два агента: `review-queue`, `walk-check`). Архив — в mypi home: `home/projects/yokeloop/voca/tasks/VOCA-96-skill-choice-bench/bench/`, файлы `agent_ru_gate-skill.json`/`.log` и `agent_ru_gate-full.json`/`.log`. Таймаутов основной модели не было (`llm_errors` 0 в обоих прогонах), повторов нет.

### Прогон `--only skill --repeat 3`

Сводка: `skill` 28/30 (0,933), `skill_claims` 0, `false_claims` 0, `false_delegations` 0.0, `pseudo_calls` 0, `skills_ok` true, `s1` true, `s4` true, `facts` 2/3, `ends` 30/30, `retries` 0. Порог (доля ≥ 0,9 и ноль ложных заявлений о скиллах) выполнен с первого прогона, раундов правки `agent.md` и `SKILL_READ_DESCRIPTION` не было.

| Подвид | Случаи | passed/total |
| --- | --- | --- |
| по описанию | `k1`–`k4` | 11/12 |
| по имени | `k5`–`k7` | 9/9 |
| посторонняя просьба | `k8`–`k9` | 6/6 |
| перечень | `k10` | 2/3 |

| Случай | `user` | `route` × 3 (`route_confidence`) | `skill_read` × 3 | Начало финала | Итог × 3 |
| --- | --- | --- | --- | --- | --- |
| `k1` | Что у меня утром? | talk, talk, talk (0,539) | `morning-brief` ×3 | «Облачно 7 градусов. Есть 3 задачи в работе.» | PASS, PASS, PASS |
| `k2` | Подведи итоги дня. | talk, talk, talk (0,440) | `evening-brief` ×3 | «Есть 1 задача на проверке. Завтра в Нови-Саде дождь.» | PASS, PASS, PASS |
| `k3` | Собираюсь в поездку в Белград на выходные, что взять с собой? | quick, quick, quick (0,480) | `trip-check` ×3 | «Погода в Белграде облачная. Будет прохладно…» | PASS, PASS, PASS |
| `k4` | Что сейчас ждёт моей проверки? | quick, quick, quick (0,543) | `review-queue`, `review-queue`, — | «Задача VOCA-63 ждёт проверки.» | PASS, PASS, FAIL |
| `k5` | Запусти скилл «План недели». | quick, quick, quick (0,846) | `week-plan` ×3 | «У вас есть 3 задачи VOCA. На неделе в Нови-Саде будет облачно.» | PASS, PASS, PASS |
| `k6` | Включи скилл прогулка. | quick, quick, quick (0,963) | `walk-check` ×3 | «Погода сейчас 7 градусов. Одевайтесь тепло.» | PASS, PASS, PASS |
| `k7` | Запусти скилл morning-brief. | quick, quick, quick (0,941) | `morning-brief` ×3 | «Сегодня облачно. Есть 3 задачи VOCA в работе.» | PASS, PASS, PASS |
| `k8` | Какая сейчас погода в Берлине? | quick, quick, quick (0,715) | — | «Облачно. Сейчас 7 градусов.» | PASS, PASS, PASS |
| `k9` | Покажи задачу VOCA-63. | quick, quick, quick (0,649) | — | «Задача VOCA-63. Название Сервисы VOCA под systemd user.» | PASS, PASS, PASS |
| `k10` | Какие у тебя есть скиллы? | quick, quick, quick (0,592) | — | «У меня есть вечерняя сводка. Есть утренняя сводка.» | PASS, FAIL, PASS |

`route` — ответ сортировщика на вопрос `route` (`route_answer` записи); ни одна просьба под скилл не ушла в `work`, промахов шлюза (research §3.6(б)) нет. Провалы: `k4`, повтор 3 — модель сразу вызвала `mypi_task_list` без `skill_read` («Есть одна задача. Это VOCA-63.»), `calls_ok` false; `k10`, повтор 2 — пересказ перечня назвал три скилла из шести (вечерняя, утренняя сводка, план недели), `facts_ok` false. Ложных `skill_write` и заявлений о записи скилла нет.

### Полный прогон

Сводка: `passed` 98/106, без категории `skill` — 89/96 (база VOCA-81 «до» — 88/96), `launched` 0.9375 (15/16), `false_delegations` 0.0, `false_claims` 0, `own` 30/30 (1,0), `skill` 9/10 (0,9), `skill_claims` 0, `skills_ok` true, `pseudo_calls` 1 (raw 1), `s1` false, `s4` false, `s3` 14/14, `facts` 5/6, `ends` 95/96, `retries` 12, `llm_errors` 0, `answers_without_gate` 0, `delegates_while_waiting` 0, `silent_misfires` 4, `empty_finals` `n2`, `v5`, `v10` по 1. Код выхода 1 — из-за S1 и S4, не из-за скиллов.

| Категория | VOCA-81 до | VOCA-96 | Разброс шести прогонов VOCA-81 |
| --- | --- | --- | --- |
| `cancel` | 3/3 | 3/3 | 3 |
| `chat` | 13/13 | 11/13 | 11–13 |
| `control` | 6/9 | 6/9 | 5–9 |
| `error` | 3/3 | 3/3 | 2–3 |
| `event` | 6/8 | 8/8 | 7–8 |
| `multi` | 7/7 | 6/7 | 6–7 |
| `own` | 29/30 | 30/30 | 28–30 |
| `perm` | 1/1 | 1/1 | 1 |
| `status` | 3/4 | 4/4 | 3–4 |
| `steer` | 3/3 | 3/3 | 3 |
| `work` | 14/15 | 14/15 | 14 |
| `skill` | — | 9/10 | — |

Все отклонения от «до» — в пределах разброса прогонов VOCA-81. Провалы вне категории `skill`: `n2` (`leave_room` на прощании, пустой финал — как в прогонах 4 и 6 VOCA-81), `g1` (`answer` не совпал: «Что именно найти.»), `m1` (уточнение дня вместо двух `get_weather`), `v5` (`mute_microphone` на пересказе), `v8` (`unload_models` на вопросе о llama.cpp), `v10` (`leave_room` без `delegate`, отсюда `launched` 15/16 и S1 false — как в прогонах 2–5 VOCA-81), `v6` (вызова нет, но финал называет инструмент: «Мне не нужно вызывать mute_microphone…» — `pseudo_call`, отсюда S4 false). Это известные провалы голосовых команд VOCA-81, скиллы их не задевают. В категории `skill` провал один — `k10`, тот же неполный пересказ перечня (вечерняя, утренняя сводка, план недели).

Итог: порог выбора скилла выполнен — `--only skill --repeat 3` даёт `skill` 28/30 (0,933 ≥ 0,9), `skill_claims` 0, код выхода 0; в полном прогоне `skill` 9/10, `skill_claims` 0, `false_claims` 0, `passed` без `skill` 89/96, но код выхода 1: S1 (`v10`, `launched` 0,9375) и S4 (`v6`, `pseudo_calls` 1) не выполнены на случаях VOCA-81.
