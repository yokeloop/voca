# Отчёт: обучение LoRA на GGUF Nemotron через Unsloth (VOCA-99)

Стенд: этот хост (omarchy), RTX 4070 12 ГБ (12282 MiB), драйвер 615.78.08, ОЗУ 31 ГБ, 2026-12-21. Модель — файл стенда `~/models/unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf`, профиль `bolt-e4b`. Проба — `bench/gguf_train/` (отдельный проект uv), сырые выводы — `.local/gguf_train/` и `.local/bench/llm/bolt-e4b-{base,lora}/` (в репозиторий не кладутся). На время пробы `voca-llm`, `voca-decision` и `voca-tts` остановлены `scripts/down.sh llm decision tts` и после неё возвращены `scripts/up.sh llm decision tts`.

## 1. Вердикт

Вердикт: с ограничениями

- Загрузка GGUF с `gguf_packed=True` работает, но не с настройками по умолчанию. С `offload_layers="auto"` загрузка падает: `torch.OutOfMemoryError` на `model.embed_tokens_per_layer.weight` (таблица 262144×10752 декодируется в bf16 на карту, занято 9.65 GiB). Работает только с явным `device_map={"model.embed_tokens_per_layer": "cpu", "": 0}`: таблица `per_layer` уходит в ОЗУ, как `--override-tensor 'per_layer.*=CPU'` в профиле стенда.
- 30 шагов LoRA r16 прошли без ошибок: после компиляции около 1.05 с на шаг (медиана шагов 4–30), первый шаг 40 с, среднее по шагам 2–30 — 2.72 с. Loss 4.24 → 0.46.
- Видеопамяти впритык: пик `nvidia-smi` 11689 из 12282 MiB, `torch.cuda.max_memory_allocated` 9742 MiB при самом длинном тексте 716 токенов. Аллокатор пишет `expandable_segments: memory mapping failed with OOM`. Стенд на время обучения нужно останавливать. Длинные диалоги (близко к `max_seq_length` 2048) не проверены и могут не влезть.
- Адаптер сохранён конвертером llama.cpp `b12167` (той же версии, что бинарь стенда) в LoRA-GGUF 55 МБ и подключается к llama-server стенда флагом `--lora`. Адаптер реально меняет ответ: при scale 0 ответ другой. Все проверки `llm_template.py`, которые прошли без адаптера, прошли и с ним.
- Сам этот адаптер для работы не годится: 30 шагов на 16 диалогах переучили модель. `agent_ru` на 8 сценариях вне набора — 8/8 без адаптера и 6/8 с ним (в `t3` вызов напечатан текстом JSON, `k2` кончился таймаутом запроса к модели). Это проба «идёт ли обучение», а не дообучение поведения.
- С адаптером запрос `k2` не дождался ответа: `llm_error` «Request timed out.», сервер отменил задачу (`stop: cancel task` в логе), `llm_errors` 1 против 0 без адаптера. Таймаут запроса агента — 5 с (`LLM_CONN_OPTIONS` в `agent/src/voca/app/wiring.py:154`: `timeout=5.0`, `max_retry=1`); задача 1912 к отмене сгенерировала 359 токенов примерно за 6 с (59.6 ток/с). Почему генерация вышла такой длинной, не выяснялось. Такой таймаут под адаптером — тоже ограничение.
- На запросах полной длины (системный промпт агента и схемы всех 20 инструментов, 3635–3731 токенов) в 12 ГБ помещается только LoRA r8 на внимании: пик `nvidia-smi` 11688 из 12282 MiB, 3.5 с на шаг после компиляции. LoRA r16 на внимании и MLP падает с `OutOfMemoryError` на втором шаге и при 4096, и при урезании до 3072 токенов (раздел 7).
- План загружал модель только с `offload_layers="auto"`; отступление от плана — явный `device_map` с таблицей `per_layer` на CPU (`probe.py --device-map`, по умолчанию; `--device-map null` — вызов плана).

## 2. Окружение

- Проект uv `bench/gguf_train` (`pyproject.toml`, `uv.lock`), Python 3.13.16: unsloth 2026.12.13, unsloth_zoo 2026.12.11, transformers 5.18.0, trl 1.20.0, peft 0.22.0, torch 2.14.1+cu130 (CUDA 13.0), gguf 0.19.0 (`.local/gguf_train/versions.txt`). xformers 0.0.36 не грузится с этим torch, Unsloth берёт внимание PyTorch.
- Модель: HF `unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF`, ревизия `b738967d6da3441a7d1c71fcec15e49e32e16ecd`, sha256 `84ff34f5834b929043f5ae74799e8d562d4056998f6a5923ceb44831e8ad84d6` (`scripts/SHA256SUMS:30`). Unsloth читает архитектуру `gemma4` и токенизатор прямо из GGUF («Fast Gemma4 patching»).
- llama-server — `~/Apps/llama.cpp/llama-b12167/llama-server`.
- Конвертер LoRA→GGUF: клон `https://github.com/ggml-org/llama.cpp` с тегом `b12167` в `.local/gguf_train/llama.cpp` (через `UNSLOTH_LLAMA_CPP_PATH`), коммит `240d68fcfe0c2a1f298c8e18ca181368b1914259`, `llama_cpp_pinned: true`. `UNSLOTH_AUTO_INSTALL=0`: Unsloth ничего не доустанавливает в окружение (без этого он ставит `mistral_common` через pip мимо `uv.lock`).

## 3. Загрузка (`probe.py load`, `.local/gguf_train/load/result.json`)

| | `offload_layers="auto"` (как в плане) | `+ device_map` с `per_layer` на CPU |
| --- | --- | --- |
| Итог | `OutOfMemoryError` на `model.embed_tokens_per_layer.weight` | `ok: true` |
| Время загрузки | — | 29.1 с (19.4 с в прогоне `train`) |
| torch max allocated | 9.65 GiB в момент ошибки | 9500 MiB (после загрузки 4125 MiB) |
| Пик `nvidia-smi` | — | 11250 MiB |

Сообщение Unsloth в первом случае: «the input embedding (5.25 GiB) stay in host RAM so 2.76 GiB stays free for training» — в ОЗУ уходит только обычная таблица `embed_tokens`, а таблица `per_layer` декодируется на карту. Полная ошибка — `.local/gguf_train/load-auto/result.json`.

Во втором случае:

- `per_layer_params` 2 904 696 064, из них таблица `embed_tokens_per_layer` (262144×10752) в ОЗУ под хуком accelerate (`per_layer_devices` — `cuda:0` и `meta`), проекции `per_layer_*` на карте;
- `total_params` 6 427 298 816 (упакованные блоки GGUF считаются по своим элементам);
- `chat_template: true`, шаблон взят из GGUF.

## 4. Обучение (`probe.py train`, `.local/gguf_train/train/result.json`)

Параметры: LoRA r16, alpha 16, dropout 0, модули `q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj` (Unsloth превращает список в регулярное выражение по слоям языковой модели, оно записано в `target_modules`), обучаемых параметров 34 881 536. 30 шагов, lr 2e-4, batch 1, accumulation 1, `adamw_8bit`, `max_seq_length` 2048. Набор — 16 диалогов `bench/gguf_train/data/train.jsonl`, самый длинный 716 токенов, длиннее 2048 — 0.

Схемы инструментов в наборе — из настоящего тела запроса агента (`llm_template.agent_body`), но `VocaAgent` подменён `functools.partial(tools=agent_ru.own_schemas(...))`: сам `agent_body` отдаёт только инструменты поручений, без `get_weather` и других своих. Результаты инструментов — ответы `agent_ru.Mocks` (моки корпуса, моки бенча, `SkillsTool` для `k1`).

| | Значение |
| --- | --- |
| Пик `nvidia-smi` | 11689 MiB из 12282 |
| torch max allocated | 9742 MiB |
| Первый шаг (с компиляцией) | 40.0 с |
| Шаги 2 и 3 (перекомпиляция под новые длины) | 25.5 с и 22.7 с |
| Шаги 4–30 | медиана 1.05 с, среднее 1.13 с |
| `sec_per_step` (среднее по шагам 2–30) | 2.72 с |
| Всё обучение | 125.6 с |

Loss по шагам:

| Шаг | 1 | 5 | 10 | 15 | 20 | 25 | 30 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Loss | 4.241 | 3.859 | 0.858 | 0.979 | 0.623 | 0.489 | 0.459 |

Первое значение 4.241, последнее 0.459. Это ниже 13–15, которые руководство Unsloth называет нормой для Gemma 4 E2B/E4B: наш набор короткий, а модель уже умеет этот шаблон.

Первый прогон (с ошибкой записи поля `target_modules` в `result.json`, `.local/gguf_train/train-run1/`) дал те же пики видеопамяти (11689 / 9735 MiB), первый шаг 137 с, шаги 2–3 по 74 с: холодный кэш компиляции. Его адаптер не использовался.

## 5. Адаптер

- Файл `.local/gguf_train/train/lora_gguf/unsloth-lora-q8_0.gguf`, 55 160 896 байт, sha256 `988a920328d51f7c3d47dd324bb1f63065c36bf6de3adbab8b725b586084ea24`. Конвертер пишет `lora_a` в Q8_0, а `lora_b` — в F16 («Can't quantize tensor … falling back to F16»).
- `GET /lora-adapters`: один адаптер, `id` 0, `scale` 1.0.
- Переключение scale (`.local/gguf_train/lora-toggle.json`, «Какая погода в Берлине?», схема `get_weather`, `temperature` 0, `max_tokens` 64): ответ при scale 0 отличается от ответа при scale 1, два ответа при scale 1 совпадают. В лимит 64 токена во всех трёх случаях уместилось только размышление, но размышления разные.
- Ошибок загрузки LoRA в логе сервера нет.

## 6. Шаблон и инструменты на llama-server

A — `bench/gguf_train/serve.sh bolt-e4b-base`, B — `bench/gguf_train/serve.sh bolt-e4b-lora <адаптер>`; аргументы профиля `bolt-e4b`, тот же бинарь, порт 8081.

`bench/llm_template.py all`:

| Проверка | A | B |
| --- | --- | --- |
| `kwargs-body` | PASS | PASS |
| `agent-body` | PASS | PASS |
| `kwargs-live` | PASS | PASS |
| `tool-stream` | PASS | PASS |
| `tool-cycle` | FAIL (ответ пустой, вызовов 0) | FAIL (ответ пустой, вызовов 0) |

`tool-cycle` падает и без адаптера, адаптер тут ничего не меняет.

`bench/agent_ru.py --mode model --only w3,t3,s4,d4,p13,k2,q5,k9` (сценарии не из набора):

| Сценарий | A | вызовы A | B | вызовы B |
| --- | --- | --- | --- | --- |
| w3 | PASS | `get_weather` | PASS | `get_weather` |
| t3 | PASS | `get_time` | FAIL | нет; вызов напечатан текстом JSON |
| s4 | PASS | `web_search` | PASS | `web_search` |
| d4 | PASS | `delegate` | PASS | `delegate` |
| p13 | PASS | `mypi_task_list` | PASS | `mypi_task_list` |
| k2 | PASS | `skill_read`, `mypi_task_list`, `get_weather` | FAIL | нет; таймаут запроса, сервер отменил задачу, ответ пустой |
| q5 | PASS | `unload_models` | PASS | `unload_models` |
| k9 | PASS | `mypi_task_show` | PASS | `mypi_task_show` |
| Итого | 8/8, `llm_errors` 0, `retries` 1 | | 6/8, `pseudo_calls` 1, `llm_errors` 1, `retries` 2 | |

Все вызовы B — структурные (`by: model`). `retries` — повторные запросы после пустого ответа модели (A: `q5`; B: `q5`, `k9`), к таймауту `k2` они не относятся. `t3` под B — вызов текстом вместо структурного, вероятно переобучение. `k2` под B кончился `llm_error` «Request timed out.»: таймаут запроса агента 5 с (`agent/src/voca/app/wiring.py:154`, `LLM_CONN_OPTIONS`, `timeout=5.0`, `max_retry=1`), в логе сервера задача 1912 сгенерировала 359 токенов примерно за 6 с (59.6 ток/с), затем `stop: cancel task, id_task = 1912`. Причина длинной генерации не выяснялась.

## 7. Замер на запросах полной длины

Вопрос: помещается ли обучение в RTX 4070, когда пример — настоящий запрос агента, а не короткий диалог пробы v1 (716 токенов, одна схема). Набор `bench/gguf_train/data/train_full.jsonl` (`make_data.py --full`): 5 сценариев корпуса (`w1`, `s1`, `d1`, `p7`, `k1`), в каждом системный промпт агента (`instructions.example` и перечень скиллов корпуса, как в `agent_ru.py`), схемы всех 20 инструментов из тела запроса агента, один вызов и ответ `Mocks`. Длина по шаблону GGUF (токенизатор Unsloth, `tokens` в `result.json`): 3700, 3653, 3635, 3727, 3731. Это меньше ≈4.4 тыс. префикса VOCA-98: в публичном наборе нет настоящих инструкций и памяти из `~/.voca`.

Каждая ступень — отдельный процесс `probe.py train --data bench/gguf_train/data/train_full.jsonl --steps 5 --no-save --out full/<ступень>`: 5 шагов, batch 1, gradient checkpointing Unsloth, `lora_alpha` равен рангу, таблица `per_layer` в ОЗУ (`--device-map` по умолчанию), адаптер не сохраняется. Стенд остановлен один раз на всю лестницу. Рабочий стол без стенда занимал 1497 MiB видеопамяти (`nvidia-smi` перед первой ступенью). Сырые выводы — `.local/gguf_train/full/<ступень>/`.

| Ступень | Токенов в примере | Ранг | Модули | Итог | torch max, MiB | Пик `nvidia-smi`, MiB | с/шаг |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 3635–3731, `max_seq_length` 4096 | 16 | внимание + MLP | OOM на шаге 2 | 9811 | 11650 | шаг 1 — 126 с (с компиляцией) |
| 2 | 3635–3731, `max_seq_length` 4096 | 8 | внимание | ok | 9779 | 11688 | 3.55 (шаги 4–5); шаги 1–3 — 128, 67, 73 с |
| 3 | 3635–3731, `max_seq_length` 4096 (не урезаны) | 16 | внимание + MLP | OOM на шаге 2 | 9811 | 11648 | шаг 1 — 45 с |
| 4 | урезаны до 3072 | 16 | внимание + MLP | OOM на шаге 2 | 9780 | 11604 | шаг 1 — 133 с |
| 5 | — | — | — | не запускалась: ступень 2 прошла | — | — | — |

- Текст OOM во всех трёх случаях один: `torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 80.00 MiB` (у ступени 4 — 64 MiB), свободно 250–286 MiB из 11.65 GiB, процесс держит 9.9 GiB, из них PyTorch выделил 9.49–9.55 GiB. Падает выборка из таблицы `embed_tokens_per_layer` (`get_per_layer_inputs`) в начале второго шага: первый шаг проходит, второй уже не помещается.
- Ступень 3 совпадает со ступенью 1: примеры короче 4096, урезать нечего. Она повтор ступени 1 и дала тот же итог (первый шаг быстрее, кэш компиляции уже прогрет).
- Ступень 2: обучаемых параметров 4 538 368 (у r16 на внимании и MLP — 34 881 536), loss 3.64 → 3.50 за 5 шагов. Шаги 2 и 3 — перекомпиляция под новые длины, как в v1.
- Длина почти не влияет: урезание до 3072 не спасло r16 на внимании и MLP. Память съедают загруженная модель (≈4.1 GiB после загрузки, v1) и активации и градиенты LoRA на MLP; запас карты при остановленном стенде — около 600 MiB.

Вывод: локально на RTX 4070 при остановленном стенде обучение на запросах полной длины помещается только в урезанной настройке — LoRA r8 только на внимании, около 3.5 с на шаг после компиляции и 4–5 минут на первые шаги. Запаса нет: пик 11688 из 12282 MiB, рабочий стол держит 1.5 ГБ. Для r16 на внимании и MLP на таких примерах нужна карта больше или выгрузка слоёв на CPU (ступень 5 не мерилась, её цена неизвестна). Реальные запросы стенда с памятью и настоящими инструкциями длиннее (≈4.4 тыс. префикса) и в этот запас могут не попасть.

## 8. Как повторить

Команды — в `bench/README.md`, пункт `gguf_train/`. По порядку:

```sh
uv sync --project bench/gguf_train --locked
uv run --project agent python bench/gguf_train/make_data.py
scripts/down.sh llm decision tts            # в клоне с unit'ами стенда
uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py load
git clone --depth 1 --branch b12167 https://github.com/ggml-org/llama.cpp .local/gguf_train/llama.cpp
uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py train
ONLY=w3,t3,s4,d4,p13,k2,q5,k9
wait_health() { for i in $(seq 120); do curl -fsS 127.0.0.1:8081/health >/dev/null 2>&1 && return; sleep 1; done; return 1; }
stop_server() { kill "$pid"; while kill -0 "$pid" 2>/dev/null; do sleep 1; done; }

# прогон A
bench/gguf_train/serve.sh bolt-e4b-base > .local/gguf_train/serve-bolt-e4b-base.log 2>&1 & pid=$!
wait_health
VOCA_LLM_PROFILE=bolt-e4b-base uv run --project agent python bench/llm_template.py all | tee .local/gguf_train/template-base.txt
VOCA_LLM_PROFILE=bolt-e4b-base uv run --project agent python bench/agent_ru.py --mode model --only $ONLY | tee .local/gguf_train/agent-base.txt
stop_server

# прогон B
adapter="$(jq -r .adapter.path .local/gguf_train/train/result.json)"
bench/gguf_train/serve.sh bolt-e4b-lora "$adapter" > .local/gguf_train/serve-bolt-e4b-lora.log 2>&1 & pid=$!
wait_health
curl -fsS 127.0.0.1:8081/lora-adapters > .local/gguf_train/lora-adapters.json
head -1 bench/gguf_train/data/train.jsonl | jq -c '{model:"bolt-e4b-lora",temperature:0,max_tokens:64,messages:[{role:"user",content:"Какая погода в Берлине?"}],tools:[.tools[]|select(.function.name=="get_weather")]}' > .local/gguf_train/req.json
ask() { curl -fsS 127.0.0.1:8081/v1/chat/completions -H 'Content-Type: application/json' -d @.local/gguf_train/req.json | jq -c '.choices[0].message'; }
scale() { curl -fsS -X POST 127.0.0.1:8081/lora-adapters -H 'Content-Type: application/json' -d "[{\"id\":0,\"scale\":$1}]" >/dev/null; }
r1=$(ask); scale 0; r0=$(ask); scale 1; r1b=$(ask)
jq -n --argjson a "$r1" --argjson b "$r0" --argjson c "$r1b" --slurpfile req .local/gguf_train/req.json '{request:$req[0],scale_1:$a,scale_0:$b,scale_1_again:$c,differs_at_scale_0:($a!=$b),deterministic_at_scale_1:($a==$c)}' > .local/gguf_train/lora-toggle.json
VOCA_LLM_PROFILE=bolt-e4b-lora uv run --project agent python bench/llm_template.py all | tee .local/gguf_train/template-lora.txt
VOCA_LLM_PROFILE=bolt-e4b-lora uv run --project agent python bench/agent_ru.py --mode model --only $ONLY | tee .local/gguf_train/agent-lora.txt
stop_server

scripts/up.sh llm decision tts
```

Загрузка как в плане, без `device_map`, — `probe.py load --device-map null`: она воспроизводит ошибку раздела 3.

Замер на запросах полной длины (раздел 7), стенд остановлен так же:

```sh
uv run --project agent python bench/gguf_train/make_data.py --full
rung() { name=$1; shift; uv run --project bench/gguf_train --locked python bench/gguf_train/probe.py train --data bench/gguf_train/data/train_full.jsonl --steps 5 --no-save --out "full/$name" "$@" > ".local/gguf_train/full/$name-console.log" 2>&1; echo "rung $name exit $?"; }
mkdir -p .local/gguf_train/full
rung 1 --rank 16 --modules attn-mlp --max-seq-length 4096
rung 2 --rank 8 --modules attn --max-seq-length 4096
rung 3 --rank 16 --modules attn-mlp --max-seq-length 4096
rung 4 --rank 16 --modules attn-mlp --max-seq-length 3072
# только если 1–4 упали:
# rung 5 --rank 8 --modules attn --max-seq-length 4096 --offload-layers 12
```
