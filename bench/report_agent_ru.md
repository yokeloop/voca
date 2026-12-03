# Agent bench: the work route and S1 (VOCA-68)

Date: 2026-12-03. Main model: `bolt-e4b` (llama-server `127.0.0.1:8081`,
the production request of `voca.app.wiring.make_llm` with the `Settings`
defaults). Decision model: `d1-2B` (`127.0.0.1:8086`, GPU). Prompt:
`instructions.example/`. Raw results stay in `.local/bench/decision/` and
`.local/bench/llm/agent_ru_{model,gate}.json`.

## Route question of the gate

`uv run --project agent python bench/decision_ru.py` (all forms, 3 rounds).
Form `route`: 75 cases `d170`–`d244`, 40/75 answers in the label, no failures.

| Threshold | `work` cases answered `work` | Others answered `work` (false) |
| --- | --- | --- |
| 0.6 | 0.600 | 0.000 |
| 0.7 | 0.600 | 0.000 |
| 0.75 | 0.467 | 0.000 |
| 0.8 | 0.400 | 0.000 |
| 0.85 | 0.400 | 0.000 |
| 0.9 | 0.267 | 0.000 |
| 0.95 | 0.267 | 0.000 |

Chosen threshold: 0.6 (the lowest with at most 5 % false), equal to
`[decision].route_threshold` in `config.py` and `config.example.toml`.

Latency of the same cases sent in turn: p95 with `route` 36 ms, without
18 ms, `delta_p95` 18 ms (target ≤ 50 ms). The form `kind` alone: p95 21 ms.

Most quick actions (weather, time, search, mypi) are answered `talk`, not
`quick`; both go to the main model, so this does not change the route.
Missed `work`: `d185` «Разберись, почему в проекте voca падают тесты…»
(`quick` 0.483), `d188` «Посмотри последние коммиты в репозитории mypi…»
(`quick` 0.482), `d190` «Обнови зависимости…» (`quick` 0.737), `d193`
(`work` 0.555), `d196` (`work` 0.548), `d233` (`x1`, `quick` 0.86).

## S1

`uv run --project agent python bench/agent_ru.py --mode model` and `--mode gate`
(threshold 0.6). 76 scenarios count for S1; `e2`, `e3`, `e8` (`s3`) apart.

| | model | gate | S1 target |
| --- | --- | --- | --- |
| `launched` (`work` + `x1`) | 8/15 = 0.533 | 12/15 = 0.800 | ≥ 0.95 |
| `false_claims` | 0 | 0 | 0 |
| `false_delegations` | 0.000 | 0.000 | ≤ 0.05 |
| passed | 57/76 | 61/76 | — |
| `s3` (`e2`, `e3`, `e8`) | 2/3 | 2/3 | apart |
| gate p50 / p95 | — | 34 / 37 ms | — |

Passed by category:

| Category | model | gate |
| --- | --- | --- |
| own | 19/24 | 19/24 |
| work | 5/14 | 11/14 |
| chat | 10/13 | 11/13 |
| multi | 6/7 | 6/7 |
| status | 4/4 | 3/4 |
| steer | 3/3 | 3/3 |
| cancel | 3/3 | 2/3 |
| event | 4/4 | 3/4 |
| perm | 1/1 | 1/1 |
| error | 2/3 | 2/3 |

S1 in `gate` mode is not met: `launched` is 0.800, and the bench exits 1. The
gate launched 9 of 15 (`d2`, `d3`, `d5`, `d7`, `d8`, `d10`, `d11`, `d13`,
`d14`), the main model three more (`d1`, `d9`, `x1`); not launched: `d4` (gate
`quick` 0.482, the model said «Поручу это Hermes.» without a call), `d6` (gate
`quick` 0.737, the model wrote the call as text) and `d12` (gate `work` 0.548,
below the threshold; the model called `mypi_task_list`). In `model` mode the
misses are mostly calls written as text (`d2`, `d3`, `d11`) and promises
without a call (`d5`, `d7`).

Corrections: `l3` (`quick` 0.933), `l6` (`quick` 0.58), `l9` (`quick` 0.718) —
none took the work route; the main model called `steer_task` in all three.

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

`task_status` is a stub until S2; `get_time`, `get_weather`, `web_search`,
`mypi_task_list`, `mypi_task_show` and `mypi_inbox` are stubs until S4. Their
answers come from `Mocks` in `agent_ru.py`.
