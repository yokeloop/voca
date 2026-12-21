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
- На запросах полной длины (системный промпт агента и схемы всех 20 инструментов, 3635–3731 токенов) в 12 ГБ помещается только LoRA r8 на внимании: пик `nvidia-smi` 11688 из 12282 MiB, 3.5 с на шаг после компиляции. LoRA r16 на внимании и MLP падает с `OutOfMemoryError` на любой мерянной длине, от 3072 до 8192 токенов. С историей разговора (6052 и 7045–7720 токенов) без выгрузки слоёв не помещается ни одна настройка, r8 на внимании тоже (раздел 7). С выгрузкой 24 слоёв в ОЗУ (`get_peft_model(offload_layers=24)`) r16 на внимании и MLP проходит 5 шагов на 3.7 тыс. токенов, 3.4–5.4 с на шаг. На длинных примерах с выгрузкой r16 тоже проходит: 6052 токена с 24 слоями — около 5.0 с на шаг, 7045–7720 токенов со всеми 42 слоями — около 6.5 с на шаг. Процесс занимает 13.1–13.8 GiB ОЗУ. Значит, настоящие диалоги длиной до 8 тыс. токенов обучать локально можно, со стендом остановленным: около 1.5–2 ч на 1000 примеров за эпоху.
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

Вопрос: помещается ли обучение в RTX 4070, когда пример — настоящий запрос агента, а не короткий диалог пробы v1 (716 токенов, одна схема). Наборы строит `make_data.py`, каждый — 5 примеров. В каждом примере системный промпт агента (`instructions.example` и перечень скиллов корпуса, как в `agent_ru.py`), схемы всех 20 инструментов из тела запроса агента, вызовы и ответы `Mocks`:

- `train_full.jsonl` (`--full`): по одному сценарию корпуса (`w1`, `s1`, `d1`, `p7`, `k1`), 3700, 3653, 3635, 3727, 3731 токенов;
- `train_full_x16.jsonl` (`--chain 16`): 16 сценариев набора v1 подряд в одном диалоге, с разных стартов по кругу, по 6052 токена;
- `train_full_x24.jsonl` (`--chain 24`): 24 сценария подряд, 7382, 7045, 7244, 7720, 7467 токенов.

Длины — по шаблону GGUF токенизатором Unsloth (`tokens` в `result.json`). Публичный префикс — около 3.6 тыс. токенов, меньше ≈4.4 тыс. префикса VOCA-98: в наборе нет настоящих инструкций и памяти из `~/.voca`. Один сценарий добавляет около 150 токенов. Поэтому длинные точки собраны цепочкой многих сценариев — так выглядит префикс с историей разговора.

Каждая ступень — отдельный процесс `probe.py train --data <набор> --steps 5 --no-save --out full/<ступень>`. Общее для всех ступеней:

- 5 шагов, batch 1, gradient checkpointing Unsloth;
- `lora_alpha` равен рангу;
- таблица `per_layer` в ОЗУ (`--device-map` по умолчанию);
- адаптер не сохраняется.

Рабочий стол без стенда занимал 1497 MiB видеопамяти (`nvidia-smi` перед ступенями, во всех четырёх остановах стенда). Сырые выводы — `.local/gguf_train/full/<ступень>/`.

| Ступень | Набор, токенов в примере | `max_seq_length` | Ранг | Модули | Итог | torch max, MiB | Пик `nvidia-smi`, MiB | с/шаг |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `train_full`, 3635–3731 | 4096 | 16 | внимание + MLP | OOM на шаге 2 | 9811 | 11650 | шаг 1 — 121 с (с компиляцией) |
| 2 | `train_full`, 3635–3731 | 4096 | 8 | внимание | ok | 9779 | 11688 | 3.55 (шаги 4–5); шаги 1–3 — 128, 67, 73 с |
| 3 | `train_full_x16`, 6052 | 6144 | 16 | внимание + MLP | OOM на шаге 2 | 9916 | 11688 | шаг 1 — 112 с |
| 3b | `train_full_x24`, 7045–7720 | 8192 | 16 | внимание + MLP | OOM на шаге 1 | 9829 | 11464 | — |
| 3b-r8 | `train_full_x24`, 7045–7720 | 8192 | 8 | внимание | OOM на шаге 2 | 9871 | 11638 | шаг 1 — 106 с |
| 4 | `train_full`, урезаны до 3072 | 3072 | 16 | внимание + MLP | OOM на шаге 2 | 9780 | 11604 | шаг 1 — 126 с |
| 3-repeat | `train_full`, 3635–3731 | 4096 | 16 | внимание + MLP | OOM на шаге 2 (повтор ступени 1) | 9811 | 11648 | шаг 1 — 39 с |
| 6a | `train_full_x16`, 6052 | 6144 | 8 | внимание | OOM на шаге 4 | 9810 | 11686 | шаги 1–3 — 4 мин 14 с вместе |
| 6b | `train_full_x24`, 7045–7720 | 8192 | 8 | внимание | OOM на шаге 2 (повтор 3b-r8) | 9871 | 11638 | шаг 1 — 41 с |
| 6c | `train_full`, 3635–3731 | 4096 | 16 | внимание + MLP, 12 слоёв в ОЗУ | OOM на шаге 3 | 9311 | 11680 | шаги 1–2 — 2 мин 7 с вместе |
| 6c-24 | `train_full`, 3635–3731 | 4096 | 16 | внимание + MLP, 24 слоя в ОЗУ | ok | 8594 | 11604 | 3.44–5.36 (шаги 4–5); шаги 1–3 — 103, 41, 59 с |
| 7a | `train_full_x16`, 6052 | 6144 | 16 | внимание + MLP, 24 слоя в ОЗУ | ok, RSS 13.8 GiB | 8750 | 11566 | ≈5.0 (шаги 2, 4, 5: 5.28, 4.74, 4.94); шаг 1 — 108 с, шаг 3 — 182 с (перекомпиляция) |
| 7b | `train_full_x24`, 7045–7720 | 8192 | 16 | внимание + MLP, 24 слоя в ОЗУ | OOM на шаге 4, RSS 13.4 GiB | 8764 | 11686 | шаги 1–3 — 3 мин 53 с вместе |
| 7b-max | `train_full_x24`, 7045–7720 | 8192 | 16 | внимание + MLP, все 42 слоя в ОЗУ | ok, RSS 13.1 GiB | 7676 | 11664 | ≈6.5 (шаги 4–5: 6.96, 6.04); шаги 1–3 — 113, 62, 66 с |
| 5 | — | — | — | — | не запускалась: ступень 2 прошла | — | — | — |

Время шагов ступеней с OOM — сколько прошло к концу последнего завершённого шага, по строке прогресса перед `Traceback` в `stdout.log`.

Ступени 6a–6c добавлены третьим остановом стенда, по решению лида: настоящие диалоги для дообучения — приватный префикс ≈4.4 тыс. плюс история разговора, поэтому длинные точки важнее повтора.

- 6a и 6b — r8 на внимании на длинных наборах. 6b повторяет 3b-r8 и дала тот же итог.
- 6c — r16 на внимании и MLP с выгрузкой слоёв в ОЗУ. Слои выгружает block swap Unsloth: `probe.py --peft-offload-layers N` передаёт `offload_layers = N` в `get_peft_model`. Тот же параметр в `from_pretrained` при `device_map` с таблицей `per_layer` на CPU Unsloth сбрасывает в 0 («needs every layer on one GPU; pass offload_layers to get_peft_model instead»).
- 6c с 12 слоями упала, поэтому в том же останове запущена 6c-24 с 24 слоями.

Ступени 7a–7b — четвёртый останов стенда, выгрузка на длинных примерах. Добавлены по решению лида; инженер затем велел остановить замеры, но к тому моменту лестница уже закончилась и стенд был возвращён. RSS — пиковая память процесса пробы (`max_rss_mib`, `getrusage`); перед ступенями в ОЗУ было доступно 20.4 из 31.2 GiB (`free -m`: 20907 из 31978 MiB). До r8 с полной выгрузкой дело не дошло: r16 с выгрузкой всех слоёв прошла на обеих длинах.

Выгрузка видна по `torch max`: 9811 MiB без неё, 9311 с 12 слоями, 8594 с 24. Пик `nvidia-smi` остаётся высоким (11604), потому что кэш аллокатора PyTorch занимает освободившееся место.

- **Текст OOM.** Везде одна ошибка: `torch.OutOfMemoryError: CUDA out of memory. Tried to allocate N MiB`, где N — 64 (3072 токена), 78–80 (≈3.7 тыс.), 126 (6052) или 148–158 (≈7.5 тыс.).
  - Без выгрузки слоёв (1, 3, 3b, 3b-r8, 4, 3-repeat, 6a, 6b): свободно 250–354 MiB из 11.65 GiB, PyTorch выделил 9.46–9.60 GiB.
  - С выгрузкой: 6c (12 слоёв) — 78 MiB, свободно 311.62 MiB, PyTorch 9.07 GiB; 7b (24 слоя) — 152 MiB, свободно 369.50 MiB, PyTorch 8.56 GiB.
  - По всем ступеням с OOM: свободно 250–370 MiB, PyTorch 8.56–9.60 GiB.
  - Падает выборка из таблицы `embed_tokens_per_layer` (`get_per_layer_inputs`). Обычно первый шаг проходит, а второй уже не помещается. На 8192 с r16 на внимании и MLP не помещается и первый.
- **Ступень 6c-24.** r16 на внимании и MLP, 34 881 536 обучаемых параметров. Loss 3.64 → 2.83 за 5 шагов. После компиляции 3.4–5.4 с на шаг. Среднее по шагам 2–5 — 27.05 с, в него входит перекомпиляция.
- **Ступень 2.** Обучаемых параметров 4 538 368, у r16 на внимании и MLP — 34 881 536. Loss 3.64 → 3.50 за 5 шагов. Шаги 2 и 3 — перекомпиляция под новые длины, как в v1.
- **Длина почти не влияет.** Урезание до 3072 не спасло r16 на внимании и MLP. Память съедает загруженная модель: torch max 9500 MiB уже при загрузке (v1), 4125 MiB после неё. Шаг обучения поверх этого почти упирается в карту: запас при остановленном стенде — около 600 MiB.
- **Ступень 3-repeat.** Это первоначальная ступень 3 лестницы: «урезать до 4096» при примерах короче 4096 совпадает со ступенью 1. Она прошла до решения лида заменить её цепочками и сохранена как повтор.

Вывод. Что помещается локально на RTX 4070 при остановленном стенде (рабочий стол держит 1.5 ГБ):

- **Без выгрузки слоёв** — только LoRA r8 на внимании и только на примерах около 3.7 тыс. токенов (публичный префикс без истории): около 3.5 с на шаг, пик 11688 из 12282 MiB. С историей (6 и 7–8 тыс. токенов) без выгрузки не помещается ничего.
- **С выгрузкой decoder-слоёв в ОЗУ** (block swap Unsloth, `--peft-offload-layers`) r16 на внимании и MLP помещается на всех мерянных длинах:
  - 3.7 тыс. токенов, 24 слоя — 3.4–5.4 с на шаг;
  - 6 тыс., 24 слоя — около 5.0 с на шаг;
  - 7–8 тыс. — только со всеми 42 слоями (с 24 — OOM на шаге 4), около 6.5 с на шаг.
  Процесс занимает 13.1–13.8 GiB ОЗУ.
- **Оценка времени.** 1000 примеров за эпоху при batch 1: около 1 ч 25 мин на 6 тыс. токенов (5.0 с × 1000) и около 1 ч 50 мин на 7–8 тыс. (6.5 с × 1000). Сверху — компиляция: 2–3 минуты на каждую новую длину. Это по 5 шагам на ступень, без долгого прогона.
- **Ограничения.** Стенд на всё время обучения остановлен. Запаса видеопамяти нет (пик 11.6–11.7 из 12 ГБ), запас ОЗУ — около 6.7 GiB (доступно было 20.4 GiB, пик процесса 13.8 GiB). Длиннее 8 тыс. токенов не мерилось.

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
rung 4 --rank 16 --modules attn-mlp --max-seq-length 3072
uv run --project agent python bench/gguf_train/make_data.py --chain 16
uv run --project agent python bench/gguf_train/make_data.py --chain 24
rung 3 --data bench/gguf_train/data/train_full_x16.jsonl --rank 16 --modules attn-mlp --max-seq-length 6144
rung 3b --data bench/gguf_train/data/train_full_x24.jsonl --rank 16 --modules attn-mlp --max-seq-length 8192
rung 3b-r8 --data bench/gguf_train/data/train_full_x24.jsonl --rank 8 --modules attn --max-seq-length 8192
rung 6a --data bench/gguf_train/data/train_full_x16.jsonl --rank 8 --modules attn --max-seq-length 6144
rung 6b --data bench/gguf_train/data/train_full_x24.jsonl --rank 8 --modules attn --max-seq-length 8192
rung 6c --rank 16 --modules attn-mlp --max-seq-length 4096 --peft-offload-layers 12
rung 6c-24 --rank 16 --modules attn-mlp --max-seq-length 4096 --peft-offload-layers 24
rung 7a --data bench/gguf_train/data/train_full_x16.jsonl --rank 16 --modules attn-mlp --max-seq-length 6144 --peft-offload-layers 24
rung 7b --data bench/gguf_train/data/train_full_x24.jsonl --rank 16 --modules attn-mlp --max-seq-length 8192 --peft-offload-layers 24
rung 7b-max --data bench/gguf_train/data/train_full_x24.jsonl --rank 16 --modules attn-mlp --max-seq-length 8192 --peft-offload-layers 42
```
