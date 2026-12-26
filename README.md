# VOCA

**VOCA v4** is a local voice assistant: a phone or browser talks to it over LiveKit, audio.cpp recognises and speaks, llama-server answers, and longer work is delegated to Hermes.

## Layout

`agent/` is the Python package `voca` (`voca web`, `voca agent`), `web/` the page, `bench/` the stand measurements, `scripts/` the stand itself. The full layout, the checks, the stand variables and the download format are in [AGENTS.md](AGENTS.md).

## Воспроизведение с нуля

### 0.1 Repository and launch

**Toolchain.** `mise.toml` pins uv 0.12.23, Node 24.21.0 and pnpm 12.6.0; `mise install` (mise 2026.11.3) installs them. If mise reports that `mise.toml` is not trusted on a new path, run `mise trust` in the clone first. uv installs Python 3.13.16 from `agent/.python-version`.

**livekit-server.** Release v1.13.11, `https://github.com/livekit/livekit/releases/download/v1.13.11/livekit_1.13.11_linux_amd64.tar.gz`. `scripts/fetch.sh` downloads the archive to `~/Apps/livekit/1.13.11/`, extracts `livekit-server` next to it and verifies both against the sha256 in `scripts/SHA256SUMS`; `scripts/fetch.sh --check` verifies without writing. `VOCA_LIVEKIT_BIN` points at the binary. The `SHA256SUMS` format is described in [AGENTS.md](AGENTS.md#downloads).

**Steps**, from the repository root:

```sh
cp .env.example .env
scripts/fetch.sh
scripts/fetch.sh --check
(cd agent && uv sync --locked)
pnpm --dir web install --frozen-lockfile
pnpm --dir web build
scripts/up.sh livekit web
curl http://127.0.0.1:8083/healthz
scripts/check-rtc.sh
scripts/down.sh
```

**Autostart.** Once the whole stand has been reproduced (0.2–1.1), the units are installed by [1.5](#15-autostart): from `loginctl enable-linger "$USER"` to `systemctl --user enable --now voca.target`.

`scripts/up.sh livekit web` starts `livekit-server --dev --logging.level info --bind 0.0.0.0 --node-ip "$VOCA_LIVEKIT_NODE_IP"` and `voca web`; without the units ([1.5](#15-autostart)) logs go to `.local/logs/<service>.log`, pids to `.local/run/`. `POST /api/token` with `{"device": "<name>"}` returns a LiveKit token for the room `voca` that dispatches the agent `voca`, and the URL in `VOCA_PUBLIC_LIVEKIT_URL`. `scripts/check-rtc.sh [page-url]` takes such a token and checks both LiveKit signalling paths the way livekit-client does (see [AGENTS.md](AGENTS.md#stand)); both lines must print `200`.

**Ports.** 7880 TCP (LiveKit HTTP and signalling), 7881 TCP and 7882 UDP (LiveKit media), 8083 TCP (`voca web`, `VOCA_WEB_PORT`).

**Variables** (`.env.example`, defaults in [AGENTS.md](AGENTS.md#stand-variables)): `VOCA_APPS_DIR`, `VOCA_MODELS_DIR`, `VOCA_LIVEKIT_BIN`, `VOCA_LIVEKIT_NODE_IP`, `VOCA_LIVEKIT_API_KEY`, `VOCA_LIVEKIT_API_SECRET`, `VOCA_WEB_HOST`, `VOCA_WEB_PORT`, `VOCA_PUBLIC_LIVEKIT_URL`. The local defaults need no edits.

**Route `voca.priney.com`.** Reachable only inside the owner's tailnet:

- Cloudflare DNS: A record `voca.priney.com` → `100.108.52.92` (the Traefik host in the tailnet), DNS only, not proxied.
- Traefik on that host, TLS by Let's Encrypt: `/` → `http://100.108.140.49:8083` (`voca web`), `/rtc` → `http://100.108.140.49:7880` (LiveKit signalling).
- Media goes directly over the tailnet to `100.108.140.49`: UDP 7882 and TCP 7881.
- In `.env`, uncomment the three values of the `voca.priney.com` block: `VOCA_WEB_HOST=100.108.140.49`, `VOCA_LIVEKIT_NODE_IP=100.108.140.49`, `VOCA_PUBLIC_LIVEKIT_URL=wss://voca.priney.com`.

Check the route with `scripts/check-rtc.sh https://voca.priney.com`. The route holds no secrets. Host and Traefik details live in the owner's deployment documentation.

### 0.2 Audio stand

audiocpp_server in two processes: Parakeet-TDT 0.6B v3 (speech recognition) on the CPU at `:8082` (service `audio`) and Qwen3-TTS (speech synthesis) on the GPU at `:8085` (service `tts`, VOCA-55). Gates G1 and G2 measured Parakeet and Supertonic 3, the earlier synthesis; the result is [bench/report_g1_g2.md](bench/report_g1_g2.md).

**audio.cpp.** Release 0.9.4 (`git: f7ac446f 2026-11-04`, `backends: cpu`), build `ubuntu-x64-cpu-portable`: `https://github.com/0xShug0/audio.cpp/releases/download/v0.9.4/audio-v0.9.4-bin-ubuntu-x64-cpu-portable.tar.gz` — sha256 `02756c556d78ccca8040cab6fbc6c7bf57d4f6ed70fe534e8a9e846bab464687`. `scripts/fetch.sh` downloads the archive to `~/Apps/audio.cpp/0.9.4/` and extracts next to it `audiocpp_server` (sha256 `b4c3e9881165ded6fd63b05e8cefcbf7517bb4c364a518e783d51d2f1a29c6dd`), `libggml.so.0`, `libggml-base.so.0` and every `libggml-cpu-*.so` (ggml picks the variant for the CPU at start; the binary finds them through RUNPATH `$ORIGIN`); each file is a `tar:` line in `scripts/SHA256SUMS`. No build from source. `VOCA_AUDIOCPP_BIN` points at `audiocpp_server`.

**Models.** Hugging Face `audio-cpp/audio.cpp-gguf`, revision `6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6`, ready GGUF files (no `audiocpp_gguf` conversion), placed by `scripts/fetch.sh` in `$VOCA_MODELS_DIR/audio-cpp/`:

- `Parakeet-TDT-0.6B-v3-GGUF/parakeet-tdt-0.6b-v3-q8_0.gguf` (915 735 760 bytes) — sha256 `6fa498f10f8cb606f041aa9512733cfee842a932359b00b0c45b9b723c4f4f4b`;
- `Supertonic-3-GGUF/supertonic-3-q8_0.gguf` (454 076 228 bytes) — sha256 `9edd05cf92feab49c6b29721d14c86566459dca7f4a6eeb99306372cdce03697`; benches only since VOCA-55 («Benches»).

**Server config.** `scripts/server.json` is a template; `scripts/audiocpp.sh audio` (or without a mode) renders it with `envsubst '${VOCA_MODELS_DIR} ${VOCA_ROOT} ${VOCA_TTS_PORT}'` into `.local/server.json`, checks `VOCA_AUDIOCPP_BIN`, the model files, the voice samples and the port, then `exec`s `audiocpp_server --config .local/server.json --no-ui`. `envsubst` (gettext) and `jq` are required. The config: `127.0.0.1:8082`, `backend: cpu`, `threads: 6` (measured against llama-server decode in the report), `lazy_load: false`, `max_loaded_models: 1`, `ui: false`, `ui_management: true`, one model:

- `asr` — Parakeet, `mode: offline`: `openai.STT` posts each segment whole, without `stream=true`, and offline mode resamples any input rate.

**TTS process.** `scripts/server-tts.json` is the second template; `scripts/audiocpp.sh tts` renders it with the same `envsubst '${VOCA_MODELS_DIR} ${VOCA_ROOT} ${VOCA_TTS_PORT}'` into `.local/server-tts.json` (the port is a bare number, so the template is valid JSON only after rendering), runs the same checks with `VOCA_AUDIOCPP_CUDA_BIN` and `exec`s it with `LD_LIBRARY_PATH` set to the binary's directory (an earlier value is kept after it). The config: `127.0.0.1:8085` (`VOCA_TTS_PORT`), `backend: cuda`, `threads: 6`, `lazy_load: false`, `max_loaded_models: 1`, `ui: false`, `ui_management: true`, one model:

- `tts` — `qwen3_tts`, `Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-q8_0_v2.gguf` (sha256 `92641a8022d521efd79a5db45e952589b3f2b781680f9abfcf26f075d37b86c6`), `mode: streaming` (`openai.TTS` always asks for `stream_format: "sse"`, which the server accepts only from a streaming model), `session_options` `{"qwen3_tts.perf_mode": "cuda_perf"}`;
- the voice is the preset `clone-perf`, also `default_voice_preset`: a clone of `scripts/voices/qwen3-vd-ru-f2.wav` (sha256 `8fb053e59a3a8576f2fd02d33eb5d7ff625712f3b6a2f07b171cf6bb02f8d512`), `reference_text` from `scripts/voices/qwen3-vd-ru-f2.txt`, `options` `{"seed": 42}`; `voice_ref` is `${VOCA_ROOT}/scripts/voices/…`, and `scripts/audiocpp.sh` stops with «образец голоса … не найден» when the file is missing;
- the agent asks for `clone-perf` at 24000 Hz with `language: "ru"` (`[agent].tts_voice`, `[agent].tts_sample_rate`).

The sample f2 is a copy of phrase 6 of the VoiceDesign run `qvd-norm` (VOCA-54); the same request does not give these bytes again, so the file in the repository is the source ([bench/report_qwen3_tts.md](bench/report_qwen3_tts.md), section 2).

**Fallback quants.** `scripts/SHA256SUMS` also lists `Parakeet-TDT-0.6B-v3-GGUF/parakeet-tdt-0.6b-v3-f16.gguf` (sha256 `1720770887bbb6ae633b3375c6ce4b76b3eaff9cd4efd7b890db734cc0adfe80`) and `Supertonic-3-GGUF/supertonic-3-f16.gguf` (sha256 `7a44c47d1f387e4fb163e2eed9615b58470c77e26ac8b2b1a6be49dfb8670899`) from the same revision; the stand does not load them, the report compares them with q8_0.

**G2 result.** Voice `F4`, Supertonic q8_0, the server's 8 inference steps, `language: "ru"`; f16 and 16 steps sounded no different. G2 passes on condition that the text is prepared before TTS. The wiring for 1.1 (two LLM turns: A without thinking, facts or numbers; B with thinking and numbers as words, then stress marks; `tools` always passed) is in [bench/report_g1_g2.md](bench/report_g1_g2.md), section 6.

**Text before TTS.** The agent writes numbers as words (`normalize_numbers` and `spell_digits` in `agent/src/voca/speech/`); a known gap is that numerals are not declined. Since VOCA-55 the agent places no stress marks and cuts no first fragment: livekit's sentence tokenizer splits the reply. ruaccent stays for the benches only. For Supertonic, which reads digits badly and does not decline numbers, the reply text was prepared further: the LLM writes numbers as words (one line in the system prompt) and ruaccent 1.5.8.3 (`agent/` dependency, with `transformers` kept below 5: with 5 ruaccent fails on words outside its dictionary) places stress marks (U+0301). Its models are Hugging Face `ruaccent/accentuator` at revision `b78ae5ea1e62beaf138bed1865cd8c3b0b5ca855`, 51 files placed by `scripts/fetch.sh` in `$VOCA_MODELS_DIR/ruaccent/accentuator-b78ae5e/`; `bench/tts_pipeline.py` loads them offline (`HF_HUB_OFFLINE=1`). ruaccent imports its rule engine code (`koziev/`) from its own package directory and otherwise downloads it unpinned, so `scripts/ruaccent-setup.sh` verifies the `koziev/` files of that set against `scripts/SHA256SUMS` and links them into the installed package in `agent/.venv`; it is idempotent and has to run again after `agent/.venv` is recreated.

**Qwen3-TTS comparison (VOCA-54).** Qwen3-TTS on the GPU against Supertonic F4. The result and the engineer's decisions are in [bench/report_qwen3_tts.md](bench/report_qwen3_tts.md).

- Models, from the same revision `6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6` in `$VOCA_MODELS_DIR/audio-cpp/` (the stand's TTS process loads 1.7B-Base q8_0_v2, the others are bench only):
  - `Qwen3-TTS-12Hz-0.6B-Base-GGUF/qwen3-tts-12hz-0.6b-base-q8_0.gguf` (1 991 217 728 bytes), sha256 `c7d0e6c9485a25ae1f6a4c0796f0023230a0051c44cbd2bd05d73770f2cce637`;
  - `Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-q8_0_v2.gguf` (2 695 186 240 bytes), sha256 `92641a8022d521efd79a5db45e952589b3f2b781680f9abfcf26f075d37b86c6`;
  - `Qwen3-TTS-12Hz-1.7B-VoiceDesign-GGUF/qwen3-tts-12hz-1.7b-voicedesign-q8_0.gguf` (2 817 000 064 bytes), sha256 `b86e03d1d2077bbaed157ab7a7fc646c3e309e69afa52c5e1c86b622b4715057`.
- audio.cpp 0.9.4 CUDA 12.8 build in `~/Apps/audio.cpp/0.9.4-cuda12.8/`, `VOCA_AUDIOCPP_CUDA_BIN`:
  - `audio-v0.9.4-bin-ubuntu-x64-cuda12.8-colab.tar.gz`, sha256 `5b6708aa781a8a7b08d506abc6104ff9e642cb33c4271c768e81205c4c8df686`;
  - `audio-v0.9.4-cudart-ubuntu-x64-cuda12.8.tar.gz`, sha256 `48ab6515a4a924c128309bdeebed10c8e6a647f0399e66d46c986c6ba4e7c50f`;
  - `libnccl.so.2`, which neither archive carries, comes from the PyPI wheel `nvidia-nccl-cu12` 2.32.3 (a `zip:` line in `scripts/SHA256SUMS`).

  The binary's RUNPATH is `/usr/local/cuda/lib64`, so it runs with `LD_LIBRARY_PATH` set to its own directory.
- Bench server: `bench/server-qwen3.json`, `127.0.0.1:8085`, `backend: cuda`; it shares the port with the stand's `tts`, so stop that first with `scripts/down.sh agent tts`. It holds six entries: `qwen-0.6b`, `qwen-1.7b`, `qwen-vd` and the same three with `-perf` (`cuda_perf`). `max_loaded_models: 1` keeps one model at a time. The voice is a preset: `clone*` for Base, `design*` for VoiceDesign. Render and start it from bash, since `scripts/env.sh` needs `BASH_SOURCE`:

  ```sh
  . scripts/env.sh
  mkdir -p .local/bench .local/logs
  envsubst '${VOCA_MODELS_DIR} ${VOCA_ROOT}' <bench/server-qwen3.json >.local/bench/server-qwen3.json
  LD_LIBRARY_PATH="$(dirname "$VOCA_AUDIOCPP_CUDA_BIN")" "$VOCA_AUDIOCPP_CUDA_BIN" --config .local/bench/server-qwen3.json --no-ui >.local/logs/qwen3-bench.log 2>&1 &
  curl http://127.0.0.1:8085/health
  ```

- Voice sample `scripts/voices/qwen3-vd-ru-f.wav`: 24000 Hz, 8.24 s, sha256 `f820c7528d48777198f938bf283577356f915ce5d74066e45987dd95a4b9fa05`.
  - It is generated once by VoiceDesign on a server holding only `qwen-vd`: `jq '.models |= map(select(.id == "qwen-vd"))'` over the rendered config.
  - Request: `curl -fsS http://127.0.0.1:8085/v1/audio/speech -H 'Content-Type: application/json' -d @scripts/voices/qwen3-vd-ru-f.request.json -o scripts/voices/qwen3-vd-ru-f.wav`.
  - Model `qwen-vd`, `seed: 42`. `instruct`: «Спокойный приветливый голос взрослой женщины, чистая литературная русская речь, ровный неторопливый темп, мягкая интонация.» Text: «Здравствуйте. Я ваш голосовой помощник: подскажу ответ, напомню о деле и найду нужную заметку.»
  - The finalist's voice is the second sample `qwen3-vd-ru-f2.wav` («TTS process»).
- Comparison commands, all `uv run --project agent python bench/tts_ru.py <candidate> --variants ru --tag <tag> --corpus orig|norm|stress …`. The candidate is, for example, `--base-url http://127.0.0.1:8085/v1 --model qwen-1.7b --sample-rate 24000 --voice clone`.
  - `check`, `render [--accent]`, `asr` (Parakeet on :8082), `replies`;
  - `listen` and `blind --tags …` for a person;
  - `bench/tts_pipeline.py --base-url http://127.0.0.1:8085/v1 --model <id> --sample-rate 24000 --voice <preset> --tag <key> chunks`.

**Requirements.** x86_64 Linux and an NVIDIA GPU with a driver for CUDA 12.8 (the TTS process and the Qwen3-TTS comparison). Each process loads its model before `/health` answers; `scripts/up.sh audio` and `scripts/up.sh tts` wait up to 120 s each.

**Steps**, from the repository root:

```sh
cp .env.example .env
scripts/fetch.sh
scripts/fetch.sh --check
(cd agent && uv sync --locked)
scripts/audiocpp.sh --check
scripts/up.sh audio tts
curl http://127.0.0.1:8082/health
curl http://127.0.0.1:8085/health
scripts/down.sh tts audio
```

`scripts/audiocpp.sh --check` checks both modes, `audio` and then `tts`. `:8082/health` answers `backend: cpu`, `models: 1`; `:8085/health` answers `backend: cuda`, `models: 1`.

**Benches** (server up), the gate details are in [bench/README.md](bench/README.md):

```sh
uv run --project agent python bench/stt_ru.py samples
uv run --project agent python bench/stt_ru.py rtf5
uv run --project agent python bench/tts_ru.py check
uv run --project agent python bench/tts_ru.py render
uv run --project agent python bench/tts_ru.py soak --variant ru
uv run --project agent python bench/audio_parallel.py
uv run --project agent python bench/tts_pipeline.py accent
uv run --project agent python bench/tts_pipeline.py run
uv run --project agent python bench/tts_pipeline.py chunks
uv run --project agent python bench/tts_pipeline.py think
```

`bench/tts_pipeline.py run` also needs `scripts/up.sh llm` (0.3). A person records the G1 phrases with `bench/stt_ru.py record` and listens with `bench/tts_ru.py listen`, `ab`, `ab2` and `bench/tts_pipeline.py listen`; recordings and synthesis stay in `.local/bench/`. Supertonic is no longer the stand's `tts`; the benches that use it (`tts_ru.py` and `tts_pipeline.py` with their defaults `--model tts`, `--voice F4`, `--sample-rate 44100`, `tts_prepare.py render` with F4 and `audio_parallel.py` with F1, all on `:8082`) take it from `scripts/server.json` of `main` commit `5946937`, the last one with the Supertonic entry: `mode: streaming`, `default_voice_preset` `F4` (chosen in G2; voices are `M1…M5`/`F1…F5`, the plugin default `ash` is rejected), and requests send `language: "ru"`, without which Supertonic reads the text as English. Render it with `git show 5946937:scripts/server.json | envsubst '${VOCA_MODELS_DIR}' >.local/bench/server-supertonic.json` and start `$VOCA_AUDIOCPP_BIN --config .local/bench/server-supertonic.json --no-ui` instead of `scripts/up.sh audio`. `ab-render`, `ab`, `ab2-render`, `ab2` and `voiceprobe` use Supertonic q8_0 and f16 as two models of one server: `jq '.max_loaded_models = 3 | .models += [(.models[1] | .id = "tts-f16" | .path |= sub("q8_0"; "f16"))]' .local/bench/server-supertonic.json > .local/bench/server-ab.json` and start `$VOCA_AUDIOCPP_BIN --config .local/bench/server-ab.json --no-ui` instead. The Supertonic benches that need stress marks also need `scripts/ruaccent-setup.sh` («Text before TTS»).

**Variables** (`.env.example`): `VOCA_AUDIOCPP_BIN`, `VOCA_AUDIOCPP_CUDA_BIN`, `VOCA_TTS_PORT`, `VOCA_TTS_URL`, plus `VOCA_APPS_DIR` and `VOCA_MODELS_DIR` from 0.1.

### 0.3 LLM stand

llama-server with the agent's model Nemotron Bolt-E4B (profile `bolt-e4b`, the default since VOCA-36, 0.3.1); LFM2.5-2.6B (`lfm2.5-2.6b`) is an alternative. Gates G3 and G4 were measured on Bolt-E4B in profile B (the per-layer embeddings stay in RAM) on b11869: [bench/report_g3_g4.md](bench/report_g3_g4.md). LFM2.5-2.6B on the E0 cases: [bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md).

**llama.cpp.** CUDA release `b12167` (`build 12167, commit 240d68fcf`), build `ubuntu-cuda-13.4-x64`, two archives:

- `https://github.com/ggml-org/llama.cpp/releases/download/b12167/llama-b12167-bin-ubuntu-cuda-13.4-x64.tar.gz` — sha256 `adf9d677741afd3bcf1f8debea51926b0341cb94c2758afa727cb3a38f0b2ac4`;
- `https://github.com/ggml-org/llama.cpp/releases/download/b12167/cudart-llama-b12167-bin-ubuntu-cuda-13.4-x64.tar.gz` — sha256 `db0c22114db5751a12ff1c970ceed6e805fb0dbde12f57ca7ddc28414079b0f5`.

`scripts/fetch.sh` downloads both to `~/Apps/llama.cpp/llama-b12167/` and unpacks them there (`untar:` in `scripts/SHA256SUMS`); `llama-server` (sha256 `5f542c73d6e2604d6e070d1435d33e39354da60c0aba36ce852cee0c3055d6be`) and its llama, ggml and CUDA libraries are verified against `scripts/SHA256SUMS`. `VOCA_LLAMA_BIN` points at `llama-server`.

`b11869` (`build 11869, commit d327bf1f0`; `llama-b11869-bin-ubuntu-cuda-13.4-x64.tar.gz` sha256 `554f4006f4e2456c4dcc0482a207230602758d3f5a700f55c8754c58f4088a29`, `cudart-llama-b11869-bin-ubuntu-cuda-13.4-x64.tar.gz` sha256 `d879e8e8070bcfcfd4f8bc01664e52787b2253409b5be4c3dd6cfd7e1409f385`, `llama-server` sha256 `ad9fa5d2ace5684e506288a3b3e117a9bf0ebcf320e1e0bdeb3bd04da82a628a`, same release URLs with `b11869`) is the build of the VOCA-4/5 measurements; it stays in `scripts/SHA256SUMS`, the stand no longer runs it.

**Model.** Hugging Face `LiquidAI/LFM2.5-2.6B-GGUF`, revision `e7caca5d835a3901a8e0d63e94009429bafafdfc`, file `LFM2.5-2.6B-Q4_K_M.gguf` (1 674 455 040 bytes, sha256 `02a8b7e17487d326e46d68ce0ba24211e1b80a14c4cd0597fa73c1cd697f52ed`), placed by `scripts/fetch.sh` in `$VOCA_MODELS_DIR/LiquidAI/`. `scripts/fetch.sh` also places the models of the alternative profiles `bolt-e4b` and `lfm3-1.7b` (0.3.1).

**Requirements.** x86_64 Linux, an NVIDIA GPU and a driver with CUDA 13.4 (the stand: RTX 4070 12 GB, driver 615.78.08). llama-server with LFM2.5-2.6B takes about 2.0 GB VRAM and 1.2–1.6 GB RAM ([bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md), section 7). Bolt-E4B, if started, takes about 3.8 GB VRAM and 2.6–5 GB RAM ([bench/report_g3_g4.md](bench/report_g3_g4.md)). No nvcc or CUDA toolkit: the CUDA libraries come from the cudart archive.

**Steps**, from the repository root:

```sh
cp .env.example .env
scripts/fetch.sh
scripts/fetch.sh --check
(cd agent && uv sync --locked)
scripts/up.sh llm
curl http://127.0.0.1:8081/health
curl -fsS http://127.0.0.1:8081/v1/models   # "id": "bolt-e4b"
```

These measurements belong to `bolt-e4b`; the LFM2.5-2.6B runs and their commands are in [bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md). Repeating G3/G4 of [bench/report_g3_g4.md](bench/report_g3_g4.md) on `bolt-e4b`:

```sh
scripts/down.sh llm
scripts/up.sh llm
uv run --project agent python bench/llm_template.py
uv run --project agent python bench/llm_ru_tools.py
uv run --project agent python bench/llm_speed.py
scripts/down.sh llm
```

`scripts/up.sh llm` runs `scripts/llama.sh`, which loads the profile `VOCA_LLM_PROFILE` (0.3.1), checks the binary, the model and port 8081, then starts; for the default profile `bolt-e4b`:

```sh
~/Apps/llama.cpp/llama-b12167/llama-server -m ~/models/unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf --alias bolt-e4b \
  --jinja --host 127.0.0.1 --port 8081 \
  -c 16384 -fa on -ctk q8_0 -ctv q8_0 \
  --parallel 1 -t 2 -ngl 99 \
  --cache-reuse 256 --override-tensor 'per_layer.*=CPU' --temp 1.0 --top-p 0.95 \
  --reasoning-budget-message $'\n\nTime is up. I stop thinking and give the user the final answer now, in Russian, without my reasoning.\n'
```

It waits up to 120 s for `/health`. Port 8081 listens on `127.0.0.1` only. The client sends `thinking_budget_tokens` (`[model].thinking_budget`, 128) in `extra_body` and no chat template kwargs. Sampling comes from the profile on the server; the client sends only the sampling values set in `[model]` of the agent config (`temperature`, `top_k`, `top_p`, `repeat_penalty`; [AGENTS.md](AGENTS.md#agent-config)). LFM2.5-2.6B always thinks: its template opens `<think>` and does not read `enable_thinking` ([bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md)).

**Variables** (`.env.example`): `VOCA_LLAMA_BIN`, `VOCA_LLM_PROFILE`, plus `VOCA_APPS_DIR` and `VOCA_MODELS_DIR` from 0.1.

### 0.3.1 LLM profiles

`VOCA_LLM_PROFILE` (default `bolt-e4b`, set in `.env` or the environment) picks the model llama-server loads. A profile is the bash file `scripts/llm-profiles/<name>.sh` with two variables: `model` (the GGUF path) and `args` (the profile's own flags: sampling from the model card and special flags). The shared flags (`--jinja`, `127.0.0.1:8081`, `-c 16384`, `-fa on`, q8_0 KV cache, `--parallel 1`, `-t 2`, `-ngl 99`) stay in `scripts/llama.sh`, and `--alias` is the profile name, so `GET /v1/models` names the profile. An unknown profile stops `scripts/llama.sh` with «профиль VOCA_LLM_PROFILE=<name> не найден» and nothing starts.

`bolt-e4b` (Nemotron) is the agent's model: the engineer's decision of 2026-11-17 (VOCA-36, the E3 acceptance) recorded in mypi home `projects/yokeloop/voca/INDEX.md` («Решения инженера по стеку»); it revises the decision of 2026-11-11, which made `lfm2.5-2.6b` the agent's model (measurements in [bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md)); the architecture documents derive:8kki4ynb and derive:eb1id854 are updated separately. `lfm2.5-2.6b` and `lfm3-1.7b` remain alternatives and start only with an explicit `VOCA_LLM_PROFILE=<name>`.

| Profile | Model | Sampling (model card) | Special flags |
| --- | --- | --- | --- |
| `bolt-e4b` (default, the agent's model) | HF `unsloth/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF`, revision `b738967d6da3441a7d1c71fcec15e49e32e16ecd`, `NVIDIA-Nemotron-3.5-Bolt-E4B-UD-Q4_K_XL.gguf`, 5.06 GB, sha256 `84ff34f5834b929043f5ae74799e8d562d4056998f6a5923ceb44831e8ad84d6` | `--temp 1.0 --top-p 0.95` | `--cache-reuse 256`, `--override-tensor 'per_layer.*=CPU'` (profile B), `--reasoning-budget-message` (when `thinking_budget_tokens` runs out, llama-server closes the thought channel by force; without the message the model goes on reasoning in the answer, and the reasoning is spoken — VOCA-36 voice check 2) |
| `lfm3-1.7b` | HF `LiquidAI/LFM3-1.7B-GGUF`, revision `cd0c74c575b5c416f3011b5b4c298077f26ca8c2`, `LFM3-1.7B-Q4_K_M.gguf`, 1 099 627 808 bytes, sha256 `3793e1e6e2266919d6e015287221b41100175a98eddaba92e111aed3b05c93c4` | General preset: `--temp 0.1 --top-k 50 --repeat-penalty 1.1` | none: no `--cache-reuse` (unsupported by this context, checkpoints are used), no `per_layer` override; ≈ 1.4 GB VRAM |
| `lfm2.5-2.6b` (alternative) | HF `LiquidAI/LFM2.5-2.6B-GGUF`, revision `e7caca5d835a3901a8e0d63e94009429bafafdfc`, `LFM2.5-2.6B-Q4_K_M.gguf`, 1 674 455 040 bytes, sha256 `02a8b7e17487d326e46d68ce0ba24211e1b80a14c4cd0597fa73c1cd697f52ed` | card: `--temp 0.1 --top-k 50 --repeat-penalty 1.1` | none: no `--cache-reuse` (shifted prefixes are not reused; the prefix cache is), no `per_layer` override; always thinks; ≈ 2.0 GB VRAM |

`scripts/fetch.sh` places the models of all profiles in `$VOCA_MODELS_DIR` (`unsloth/`, `LiquidAI/`).

**Switching the model**, from the repository root:

```sh
scripts/down.sh llm
VOCA_LLM_PROFILE=lfm2.5-2.6b scripts/up.sh llm   # or VOCA_LLM_PROFILE=lfm2.5-2.6b in .env
curl -fsS http://127.0.0.1:8081/health
curl -fsS http://127.0.0.1:8081/v1/models          # "id": "lfm2.5-2.6b"
```

`scripts/up.sh llm` without `VOCA_LLM_PROFILE` goes back to `bolt-e4b`.

With the units installed ([1.5](#15-autostart)) `VOCA_LLM_PROFILE=lfm2.5-2.6b scripts/up.sh llm` refuses and names `--direct`: the unit would not see the variable. Two ways:

- the profile in `.env`, then `scripts/down.sh llm && scripts/up.sh llm`;
- once: `scripts/down.sh llm`, then `VOCA_LLM_PROFILE=lfm2.5-2.6b scripts/up.sh --direct llm`. Back: `scripts/down.sh llm && scripts/up.sh llm`.

Exactly one model is loaded at a time: there is one `llm` service on one port, 8081.

**Adding a profile:** a file `scripts/llm-profiles/<name>.sh` with `model` and `args`, plus the GGUF line in `scripts/SHA256SUMS`.

The runs on the E0 cases: LFM3-1.7B — [bench/report_lfm3_1_7b.md](bench/report_lfm3_1_7b.md), LFM2.5-2.6B — [bench/report_lfm2_5_2_6b.md](bench/report_lfm2_5_2_6b.md).

### 0.4 Hermes preflight

`bench/hermes_runs.py` plays the VOCA agent against the Hermes Runs API and checks gate G7; the result is [bench/report_g7.md](bench/report_g7.md). Since VOCA-100 the VOCA agent reaches Hermes over A2A through the bridge `hermes-a2a` ([1.3](#13-delegation)); this bench still checks the Runs API itself.

**What it needs.**

- The main Hermes profile with its API server on port 8642 (`API_SERVER_ENABLED=true`, `API_SERVER_KEY`, `API_SERVER_HOST`, `API_SERVER_PORT=8642` in the profile's `.env`).
- The entry `https://hermes.priney.com`: Cloudflare DNS-only A record → `100.108.52.92`, Traefik on that host, reachable only inside the owner's tailnet; every request needs the key.
- MCP mypi in that profile (`mcp_servers.mypi`, `http://100.108.140.49:8737/mcp`) with a mypi write token, for `delegate`.

**Variables** (`.env.example`):

- `VOCA_HERMES_URL` — `https://hermes.priney.com`.
- `VOCA_HERMES_KEY` — the `API_SERVER_KEY` from the Hermes profile's `.env`; it stays in your `.env` and is never committed.

Since VOCA-35 the stand's `.env` points at the Hermes profile `voca` ([1.3](#13-delegation)); to rerun G7 against the main profile, set these two variables to the main profile's URL and key.

**Steps**, from the repository root:

```sh
cp .env.example .env
# set VOCA_HERMES_URL and VOCA_HERMES_KEY in .env
(cd agent && uv sync --locked)
set -a; . ./.env; set +a
uv run --project agent python bench/hermes_runs.py
```

Without a subcommand the script runs `all`: `preflight`, `create`, `resume` (a separate process, the agent restarted while the run is running), `conflict`, `session`; each prints `PASS <phase>` or `FAIL <phase>`, and the exit code is 0 only when all pass.

These subcommands change state outside the repository and need the owner's permission:

- `delegate` — Hermes writes a journal note to the mypi task VOCA-3 through MCP mypi.
- `restart --phase start`, then a gateway restart, then `restart --phase verify` — interrupts the Hermes gateway and every session it serves.
- `backend-down [--deadline 600]` — needs a temporary provider `voca-unreachable` in the profile's `config.yaml`, removed afterwards.

Phase logs (requests without keys, responses, SSE events) go to `.local/bench/hermes/`. Host, Hermes profile and Traefik details live in the owner's deployment documentation.

### 0.5 LiteLLM route

**What it is for.** The agent's session summariser (E2) and memory model (E4) call a cloud model, `glm-5.3-flash`, through the owner's LiteLLM proxy. It does not use the local llama-server.

**What it needs.**

- The entry `https://litellm.priney.com`: a Cloudflare DNS-only A record → `100.108.52.92`, and Traefik on that host with a dynamic file that routes the name to the LiteLLM proxy. TLS comes from Traefik's existing DNS-01 resolver. The entry is reachable only inside the owner's tailnet.
- A separate LiteLLM virtual key with `key_alias` `voca`. It can be revoked without touching other clients.
- Every API request (`/v1/...`) needs the key; `/health/liveliness` answers without it.

**Variables** (`.env.example`):

- `VOCA_LITELLM_KEY` — the virtual key; it stays in your `.env` and is never committed.

**Checks**, from the repository root, without printing the key:

```sh
set -a; . ./.env; set +a
getent hosts litellm.priney.com
curl -fsS -H "Authorization: Bearer $VOCA_LITELLM_KEY" https://litellm.priney.com/v1/models | jq -r '.data[].id' | grep -x glm-5.3-flash
curl -s -o /dev/null -w '%{http_code}\n' https://litellm.priney.com/v1/models
```

The first `curl` prints `glm-5.3-flash`, the second prints `401`.

Host, LiteLLM and Traefik details, and how to revoke the key, live in the owner's deployment documentation.

### 1.1 Agent

The `agent` service is the voice agent: a LiveKit worker (`voca agent start`) that joins the room `voca` when a participant enters and talks in Russian — Silero VAD, STT on audio.cpp `:8082`, the LLM on llama-server with the `delegate` tool (gives a task to Hermes, [1.3](#13-delegation)), the task and model tools and the own tools (`get_time`, `memory_read`, `memory_write`, `skill_read`, `get_weather`, `web_search`, `mypi_*`, «Own tools» below), text preparation (numbers as words; no stress marks and no first fragment, livekit's sentence tokenizer splits the reply) and Qwen3-TTS with the voice preset `clone-perf` on the audio.cpp TTS process `:8085`. It needs the whole stand: LiveKit, both audio.cpp processes ([0.2](#02-audio-stand)), llama-server ([0.3](#03-llm-stand)) and the page ([0.1](#01-repository-and-launch)).

**Steps**, from the repository root:

```sh
(cd agent && uv sync --locked)
pnpm --dir web install --frozen-lockfile
pnpm --dir web build
mkdir -p ~/.voca/instructions && cp -rn instructions.example/. ~/.voca/instructions/
cp -n config.example.toml ~/.voca/config.toml
scripts/up.sh
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8084/
scripts/down.sh
```

`scripts/up.sh` without arguments starts `livekit audio tts llm decision web agent` in that order; `agent` is up when `http://127.0.0.1:8084/` answers `200` (503 until the worker has registered with livekit-server). `scripts/down.sh` stops `agent` first. With the units installed `scripts/up.sh` and `scripts/down.sh` go through `systemctl --user` ([1.5](#15-autostart)).

**Talking.** Open `http://127.0.0.1:8083/?device=host`, press «Подключиться» and allow the microphone. The page publishes the microphone with echo cancellation, noise suppression and auto gain and plays the agent. The first screen is the eye with its ring: the running arc while Hermes works on a task, glowing ticks on the rim for pending approvals and questions (one to three, blinking above three), a crossed-out microphone under the eye while the microphone is off; «нет связи» and «отключено» show no marks. At the bottom of the eye, under the crossed-out microphone, runs a line with the user's recognised speech: it updates while the speech is recognised, slides to the last words when it does not fit, and fades 2 s after the end of the phrase; «нет связи», «отключено» and an inactive page do not show it. The eye has seven states: «отключено» — the page is not connected or another device is active; «нет связи» — no room or no agent in it; «говорит» — the agent speaks, and the eye moves with the level of its voice; «спит» — the `llm` model is unloaded (polled from `/api/models` every 5 s); «жду обращения» — wait mode; «думает» — the agent thinks; «слушает» — otherwise. The state word sits top left, and next to it the listening-mode pill «Жду имени» / «Слушаю всё» opens a popover with both modes. Under the eye go one error line, then the agent's subtitles in two lines, which fade 2 s after its final segment or at once when it stops speaking; while the agent waits for its name the subtitles give way to the hint «Позовите агента по имени», and while the agent runs a tool the hint shows the call's label, for example «Время» or «Скилл · morning-brief». A floating dock at the bottom holds «История», «Запросы» with a badge, the microphone ([1.4.1](#141-voice-control)) with a ring that grows with the microphone level, «Отключиться» and «Ещё». The badge counts pending requests — approval requests (`waiting_approval`) and Hermes questions (`waiting_answer`), the same number as the ticks on the rim; it is hidden at 0 and in «нет связи» and «отключено». «Запросы» opens a bottom sheet with only those requests: the kind («Подтверждение» or «Вопрос Hermes»), the age, the title, the command in one line cut to 120 characters and «Да», «Нет» and «Отменить»; a question shows its choices with «ответьте голосом» and «Отменить»; an empty sheet shows «Запросов нет». «История» opens the chat full screen: the replies of `вы` and `агент` as bubbles in time order, the compaction markers, the Hermes tasks, a row for every tool and skill call with its label and status («идёт», «готово», «ошибка», «отменено»; past calls come back with the history) and a «думает» indicator, scrolled to the latest reply and following live replies; its bottom row holds only the microphone, there is no text field. «Ещё» opens a menu: this device, «Модели», «Компоненты», «Инструкции агента», «Звуковые сигналы» and «Отключиться от комнаты». Before «Подключиться» and on a device that is not active the page shows the «отключено» screen with «Подключиться» or «Активировать здесь»; without a room or an agent it shows «нет связи» with «Подключиться заново» and, on the device that was active, «Открыть чат». The layout follows the window: a phone; a tablet held upright, with a «Чат / Запросы» panel under the eye; a desktop or a tablet held sideways, with that panel as a column on the right; a small square or a phone held sideways, with the eye, the subtitles, the requests pill and the microphone at the top right. A sheet closes by a swipe down or sideways, Escape and a press outside it; the chat closes by «Закрыть», a sideways swipe and Escape. «Отключиться» leaves the room. The agent stays in it until livekit-server closes the empty room (`departure_timeout`, 20 s): «Подключиться» within that window returns to the same job and conversation; later the room closes and the next «Подключиться» gets a new job, which lifts the conversation from the session store (`~/.voca/sessions.sqlite3`, [AGENTS.md](AGENTS.md#session-store)): the agent remembers what was said; on every join the page shows the session's last replies (`[session].history_on_join`, 50 by default) and the compaction markers «контекст сжат · ЧЧ:ММ» from the agent's `voca.history` message, then the new ones. The agent listens and speaks through one active device: the first page to connect becomes active. A second page (a new `?device=`, a private window, cleared storage) shows «отключено», where the agent is and «Активировать здесь», holds no microphone and does not hear the agent; «Активировать здесь» moves the agent to it in one press. When the active page leaves, no page is active until «Активировать здесь» is pressed or a new page connects; a device that comes back while none is active becomes active again.

**Eye lab.** Open `http://127.0.0.1:8083/lab.html` (on the stand `https://voca.priney.com/lab.html`); choose the view (one eye or all seven states side by side), one of the seven states, the ring marks (Hermes, pending requests 0/1/3, microphone off), a test caption («подпись», the line under the eye), the level source (microphone — asks for the microphone on press, synthetic, zero) and a manual lid («ручное веко»: closure 0..1 and tilt −30…+30°, over the state's lid); each cell shows its frames per second; the page needs no agent and no LiveKit.

**Port.** 8084 TCP, the worker's health endpoint (127.0.0.1, `VOCA_AGENT_PORT`).

**Decision service.** `decision` is the decision model of the reply sorter and the questions of the notification stream ([1.3](#13-delegation)): LiquidAI d1-2B (`d1-2B-Q4_K_M.gguf`, `scripts/SHA256SUMS`, downloaded by `scripts/fetch.sh`) on a second llama-server (`scripts/decision.sh`), `127.0.0.1:8086`, `POST /v1/systemone`. It runs on the GPU by default (`VOCA_DECISION_NGL`, 99; ~1.3 GB VRAM next to the LLM); `VOCA_DECISION_NGL=0` runs it on the CPU, where one answer takes ~4–5 s ([bench/report_decision.md](bench/report_decision.md)). `scripts/up.sh decision` starts it (ready on `/health`), `scripts/down.sh decision` stops it. The agent reaches it at `[decision].url` (`VOCA_DECISION__URL`); without it nothing is approved or denied by voice, the buttons answer. On every user reply it answers whether the reply is noise or a reply, while approval requests wait also whether the user asks to read them, and in the notification stream what the user answers to the request read.

**Sorter and glue.** While the agent speaks (its current speech has sounded and is not done and not interrupted, a VAD pause included) the sorter stands in `stt_node`: a final transcript judged noise is not passed on, no turn starts, and the paused speech resumes after livekit's `false_interruption_timeout` (2 s, not a VOCA setting). Before the reply's first sound (thinking) a final transcript passes `stt_node` unjudged, so a continuation of an unanswered fragment can be glued. In silence, and for such a transcript, the sorter is asked in `on_user_turn_completed`, and noise ends the turn with `StopResponse`; a reply already judged in `stt_node` is not asked again, and a reply that glues to a fragment is never dropped as noise. Only a reply of at most `[decision].sorter_max_words` (4) words with none of `sorter_keep_words` (нет, не, ни, стоп, да, давай, хватит, стой, подожди, подождите, погоди, замолчи, замолчите, достаточно, тихо) and not starting with a lowercase letter (a continuation of the user's phrase) is dropped as noise. Stop commands (хватит, стой, подожди, замолчи, достаточно, тихо…) are keep words, so said during the agent's speech they interrupt it. When the sorter fails or times out (`sorter_timeout_s`, 0.3 s) while the agent speaks, the length threshold decides: a reply of fewer than `sorter_min_words` (2) words without a keep word and not starting with a lowercase letter is dropped; in silence a failure gives an ordinary turn. With `[decision].enabled = false` there is no sorter and no filter. A user fragment the agent did not answer aloud (its reply was interrupted before the first sentence ended) is glued to the next reply when the gap is within `[agent].glue_window_s` (3.0 s): the cancelled turn leaves the context and stays only in the archive. When livekit gives no speech times for a turn (the user turn was cleared before its end), a missing end or start of speech is replaced by that message's creation time. `delegate` waits `[agent].action_silence_s` (0.5 s) of user silence, counted from the end of speech or the last final transcript, whichever is later; when the user spoke again after the last final transcript, it first waits for that speech's final transcript (STT gives it ~0.7–0.9 s after the end of speech), at most 3 s after the end of speech. If the turn is interrupted meanwhile, the task is not sent and the tool answers `"event": "not_sent"`. Measured on the VOCA-46 stand (the 12 questions of the g6 corpus, `bench/report.py`), `[agent].endpointing_min_delay` 0.2 with `preemptive_generation = true` cut the warm `e2e_latency_ms` p50 from 2700 to 1656 ms and p95 from 5066 to 3515 ms against 0.5 and false, so these are the defaults now (in the 0.5/false run the paused reply was not glued because of the `delegate` hold race this task fixed).

**Work route.** With every `plain` and `read` sort the decision model also answers `route` (`work`, `quick`, `talk`, `steer` — a correction of a task Hermes already runs, `end` — the user ends the conversation; `[decision].sorter_route_instructions`, `sorter_route_criteria`). A reply glued to a fragment, or made of several replies judged in `stt_node`, gets one more question with only `route` on the final text; its failure sends the turn to the main model. When the answer is `work` with a confidence of at least `[decision].route_threshold` (0.4) and Hermes is configured, the code gives the reply to Hermes itself and the main model is not called on that turn ([1.3](#13-delegation)); while a task waits for an answer to a Hermes question, a `work` answer goes to the main model (`routed` with `steer`). Any other answer gives an ordinary turn.

**Wait mode.** With `[activation].enabled = true` the agent starts every job waiting to be addressed. A final transcript without a word of `[activation].names` (a word one letter away — one replaced, added or removed — from a name of four letters or more counts as the name) is dropped in `stt_node` without the decision model: no transcript on the page, no turn, nothing in the context and no text in the JSONL (a `wait_drop` row with `stage` `name`). A reply with a name goes to the decision model, which answers `kind`, `route` and `call` in one call (`ask` is `read` while requests wait, `plain` otherwise); a `call` answer with a confidence of at least `call_threshold` (0.7), or a failure of the model (a disabled model included), switches the agent to the conversation and the reply goes on as a turn (the model gets `[activation].call_timeout_s`, 1.5 s, for a reply heard while waiting, not `sorter_timeout_s`); an `other` answer or a lower confidence drops it (`wait_drop` with `stage` `model`). A name alone («Джарвис.») only switches. The agent waits again `idle_s` after the last activity on either side (the user's or the agent's speech state, a final transcript), when nothing pauses it at that moment (the approval stream is open, Hermes waits for an answer or an approval); and on a command: a reply whose words without the name equal one of `[activation].stop_phrases`, or whose every clause between punctuation marks (`, . ; ! ? : …`, a dash) does (ё as е; default «отбой», «спасибо всё», «всё», «всё пока», «пока», «жди обращения», «ждать обращения», «хватит», «на сегодня всё», «всё хватит», «хватит на сегодня», «на сегодня хватит», «мы закончили», «закончили»; «Джарвис, всё, пока», «Жди обращения.», «Всё, хватит на сегодня.»; «Всё, а который час?» is not a command) — whatever the decision model answers, and with the model off or failed; «стоп» is not a command, it stops the agent's speech. A free-form farewell ends the conversation when the decision model answers the reply's `route` question with `end` (the user ends the conversation) at a confidence of at least `[activation].end_threshold` (0.85). Either way the agent says «Жду обращения.» and the main model is not called on that turn. The exact command «Отключись» (with the agent's name or without) ends neither way: the code handles it before the main model ([1.4.1](#141-voice-control)). A stop phrase, an `end` reply or «Отключись» said over the agent's speech is never dropped as noise. A reply glued to an earlier fragment ends the conversation by a command or by its own `route` answer when `stt_node` sorted it; a turn made of several replies judged in `stt_node` ends it only by a command. While the approval stream is open neither applies: the reply goes to the stream (its `exit` move) and the mode stays. With the wait mode off an `end` answer is an ordinary turn, like `talk`. A Hermes announcement while waiting is spoken and opens the conversation. `enabled = false` keeps the former behaviour: the agent hears everything. The state word shows «жду обращения» while waiting and the agent state («слушает», «думает», «говорит») in the conversation. The mode item «Жду имени» switches to waiting from `off` and from the conversation, «Слушаю всё» returns the former behaviour; a tone sounds when the agent switches to the conversation and another after it ends (see «Signals»). A choice made by the mode switch lasts until the agent restarts, then the mode comes from `[activation].enabled` again; the switch works with `enabled = false` and without Hermes. «Жду имени» always acts, also while the approval stream is open and while Hermes waits for an answer or an approval: while waiting, a spoken answer to an open request needs the name, and the card buttons keep working. The format is in [AGENTS.md](AGENTS.md#client-channel).

**Signals.** The page synthesizes five short signals (Web Audio), only on the active device, all under one volume ceiling below the agent's speech:

| Signal | When | Sound |
| --- | --- | --- |
| listening | `mode` `wait → talk` | rising two-tone |
| end of conversation | `mode` `talk → wait`, after the agent finishes its farewell (or after `END_WINDOW_MS`, 2 s, if the agent does not speak) | falling two-tone |
| microphone | the microphone button or the RPC `voca.microphone` | a high click when switched on, a low click when switched off |
| request or event | a task card moves to `waiting_approval`, `waiting_answer`, `succeeded` or `failed` | double tone |
| error or lost connection | a component goes `ok → down`, or the page that was active loses the agent | low long tone, once per loss |

Sound turns on with the first press of «Подключиться», of the mode pill or of a mode item; before that there are no signals. The switch «Звуковые сигналы» in «Ещё» turns this page's tones off; it is kept in the browser of the device (`localStorage` `voca-signals`), is on by default and does not touch the agent's voice.

**Own tools.** The main model has its own tools besides the task and model tools: `get_time` (the time, date and weekday in Russian; an IANA zone such as `Asia/Tokyo`, without it the local time; `zoneinfo` only, no network), `get_weather` (Open-Meteo, no key: the city in the nominative, `day` `today`, `tomorrow` or `week`; without a city and without `weather_city` it answers «Назови город» and the agent asks), `web_search` (Firecrawl `POST /v2/search`, three results: a title of at most 80 characters, a description of at most 200 and the address; only for fresh data, deep research goes to `delegate`), `mypi_task_list`, `mypi_task_show` and `mypi_inbox` (the tasks and unread messages of `mypi serve`), `memory_read` and `memory_write` (the memory file, «Memory» below), `skill_read` (the body of a skill from the listing by its name, `SkillsTool`, «Instructions» in [1.2](#12-product-pipeline)). `skill_write` is not an own tool but a method of the agent, like `delegate` («Skills» in [1.2](#12-product-pipeline)). `get_time`, `memory_read`, `memory_write` and `skill_read` are always on, without `[tools]`; without the `[tools]` section of `~/.voca/config.toml` (`VOCA_CONFIG`) only they are on; the section turns on `get_weather`, `firecrawl_key_file` turns on `web_search`, `mypi_url` with `mypi_token_file` turns on the three `mypi_*` tools ([AGENTS.md](AGENTS.md#agent-config)). The Firecrawl key and the mypi token are read only from those files and live only in the HTTP headers; a missing or empty file turns the tool off with a warning naming the path. mypi is read only through `GET /v1/tasks`, `GET /v1/tasks/{KEY}` and `GET /v1/events?to=…&delivered=false` with a `read` token, so reading the inbox never marks it delivered. On the first own tool call of a turn the code says a filler phrase from the pool of the tool's kind (time, weather, search, mypi, memory read, memory write, skill), never one of the last five; `delegate` and the task tools have no filler. A repeated call with the same arguments in the same turn returns the earlier result with `"repeated": true` without the network; `memory_write` is never repeated from the cache, and a successful `memory_write` makes the next `memory_read` of the turn read the file again; a repeated `skill_read` of the same name in a turn comes from the cache too, an unknown name included. A turn makes at most 4 tool calls; after them the model answers with `tool_choice` none. A tool call the model prints as text — the Gemma form `get_weather{city:<|"|>Берлин<|"|>}` or, for a known tool name, the parenthesised form `web_search(query="протокол MCP")` — is run as a real call when the tool is on in that turn, otherwise cut, and is never spoken.

**Variables** (`.env.example`, defaults in [AGENTS.md](AGENTS.md#stand-variables)): `VOCA_LIVEKIT_URL`, `VOCA_AUDIO_URL`, `VOCA_TTS_URL`, `VOCA_LLM_URL`, `VOCA_AGENT_PORT`, `VOCA_STATE_DIR`; the agent's behaviour lives in `~/.voca/config.toml` (`VOCA_CONFIG`, sample `config.example.toml`, [AGENTS.md](AGENTS.md#agent-config)); a one-off override is `VOCA_<SECTION>__<FIELD>`, which under the units needs `scripts/up.sh --direct agent` ([1.5](#15-autostart)); a broken file stops `scripts/up.sh agent` with the line `конфиг не прочитан`.

**Memory.** `~/.voca/memory.md` (`[memory].path`, `VOCA_MEMORY__PATH`) holds facts about the user; the agent appends it to the instructions under the header «[ПАМЯТЬ — ТОЛЬКО СПРАВКА]» at job start, after an adopted summary and when the instructions change. A missing or empty file means no memory; the file is written by hand, by the memory model and by the agent's tools ([AGENTS.md](AGENTS.md#agent-memory)). In the conversation the agent reads the file with `memory_read` and changes it at once with `memory_write` (`add`, `replace`, `remove` an entry; atomic write; `add` and `replace` over `max_chars` are refused); it speaks about memory only by the tool's answer (the prompt `instructions.example/agent.md`), and the agent bench counts false claims ([bench/README.md](bench/README.md)). The memory block in the instructions is not refreshed after such a write until the next load. Every `[memory].every_turns` (10) user turns the memory model (`[memory.model]`, `glm-5.3-flash` through LiteLLM, [0.5](#05-litellm-route)) adds, replaces and removes its entries from the new archive messages, within `[memory].max_chars` (2200); its cursor is `~/.voca/memory.state.json`, deleting it makes the next run read the archive from the start ([AGENTS.md](AGENTS.md#agent-memory)).

**Events.** The agent appends to `.local/events.jsonl` (`VOCA_STATE_DIR`); `voca web` and `voca models` append there too, only `models` rows. One JSON object per line with `ts`, `session` (the job id), `turn` (the user's turn number), `device` and `kind`: `user_input_transcribed`, `agent_state`, `user_state`, `metrics`, `false_interruption`, `interruption`, `error` (`component`, `recoverable`, `message`), `instructions`, `context_trimmed`, `context_mismatch` (`n_ctx`, `context_tokens`: llama-server `-c` differs from `[model].context_tokens`), `session_restored` (`session_id`, `items`, `estimate`), `session_write_failed` (`error`), `compaction` (`trigger`: `threshold`, `idle` or `daily`, `estimate_before`, `after`, `folded_turns`, `ms`, `summary_tokens`), `compaction_failed` (`trigger`, `reason`, `estimate_before`, `ms`; `error` — the exception class, only when the summary task raised), `compaction_blocked` (`strikes`, `estimate`, `threshold`, `retry_in_s`: compaction is paused after two adoptions that left the estimate above the threshold), `memory_loaded` (`chars`, `sha256`: the memory file was read into the instructions), `memory_updated` (`added`, `replaced`, `removed`, `chars_before`, `chars_after`, `messages`, `user_turns`, `last_message_id`, `ms`, `attempts`: the memory model's operations were applied), `memory_failed` (`reason`, `ms`, `messages`, `attempts`; `error` — the exception class; `reason` `changed`: the file changed while the memory model was thinking, the run is dropped and repeated at the next turn boundary), `task` (delegation, [1.3](#13-delegation)), `sorter` (`branch`: `stt`, `hook`, `stream` or `wait` (without `text` in `wait`), `ask`: `plain`, `read`, `stream`, `route` or `answer`, `text`, `speaking`, `choice` (`noise` or `reply`, null in the stream, for `route` and for `answer`) and `confidence`, `read` and `read_confidence`, `move` and `move_confidence`, `route` and `route_confidence`, `answer` and `answer_confidence`, `call` and `call_confidence`, or `fallback` — the failure reason, `ms`, `dropped`), `mode` (`from`, `to`: `off`, `wait` or `talk`, `by`: `call`, `event`, `idle`, `end`, `phrase` or `button`, `confidence` with `by` `end`, `confidence` with `by` `call`, `fallback` — the decision model's failure reason, `disabled` when it is off: a change of the wait mode), `wait_drop` (`stage`: `name` or `model`, `ms` with `model`; no text: a reply dropped while waiting), `approval_stream` (`action`: `open`, `close`, the stream's step or `gone`, `exit`, `failed`, `resumed`; [1.3](#13-delegation)), `tools` (`names`: the own tools on at job start), `filler` (`tool`, `text`), `text_call` (`name`, `executed`), `tool_limit` (`calls`, `dropped`), `llm_retry` (`reason`: `empty`, `recovered`, `plain`: the main model's streamed turn ended with neither text nor a tool call and was asked once more by a non-streamed request; `recovered` false — that answer was empty too or the request failed), `glue` (`removed`, `fragment`, `gap_s`), `routed` (`action`: `delegated`, `failed`, `steer`, `deferred`, `answered` or `explained`, `id`: the task key or null, `text`, `route_confidence`: the work route, [1.3](#13-delegation); `steer` is a `work` answer while a task waits for an answer to a Hermes question, the turn goes to the model; `explained` is a question about a Hermes question, explained by a side call, with `ms`), `answer_check` (`gate_confidence`, `verdict`, `reason`: null, `timeout`, `error` or `unparsed` when the verdict is `other` for want of a valid reply, `ms`: the side-call check of an uncertain answer to a Hermes question), `question_reminded` (`id`, `request_id`: a waiting Hermes question repeated once by the code after an ordinary turn, logged when the repeat played to the end), `models` (`action`: `unload` or `load`, `by`: `tool`, `voice`, `web` or `cli`, `names`, `error`: null or the failure; a `web` or `cli` row has `session` `"web"` or `"cli"`, `turn` 0 and an empty `device`, [1.4](#14-model-memory)), `close` and one `turn` row per agent reply. A `turn` row carries `user_text`, `text`, `e2e_latency_ms`, `first_audio_ms`, `end_of_turn_delay_ms`, `transcription_delay_ms`, `stt_ms`, `llm_ttft_ms`, `first_sentence_ms`, `tts_ttfb_ms`, `tokens_in`, `ctx_size`, `cached_tokens`, `cache_hit`, `first_fragment`, `first_fragment_chars`, `prepare_ms`, `leftover_digits`, `markdown_removed`, `interrupted`, `started_speaking_at`, `stopped_speaking_at` and `cold`. The file grows by about 40 KB a day and is not rotated; to start a new one between runs, `mv .local/events.jsonl .local/events-$(date +%F).jsonl` while no conversation is open. The worker log is `journalctl --user -u voca-agent` under the units, `.local/logs/agent.log` on the direct path.

**G5 (barge-in on speakers).** Needs the speakers as the default output, the host's microphone and PipeWire with `pw-record`, `pw-link` and `pactl`. Per variant: `scripts/down.sh agent`, `VOCA_AGENT__INTERRUPTION_MIN_DURATION=<x> VOCA_AGENT__AEC_WARMUP=<y> scripts/up.sh --direct agent`, then «Отключиться» and «Подключиться» on the page (back: `scripts/down.sh agent && scripts/up.sh agent`); `uv run --project agent python bench/barge_in.py record --run <run>` runs for the whole run, then `analyze`, `false` and `history` (`bench/README.md`). G5 is prepared but not run: the stand has no speakers, only a headset (the engineer's decision of 2026-11-13: «Отложить G5 до колонок»); the thresholds stay the `Settings` defaults (`[agent]` `interruption_min_duration` 0.5, `interruption_min_words` 0, `aec_warmup` 3.0). The status, the method and the runbook for the future run are in [bench/report_g5.md](bench/report_g5.md).

### 1.2 Product pipeline

**Instructions.** The agent reads `SOUL.md`, `user.md` and `agent.md` from `VOCA_INSTRUCTIONS_DIR` (default `~/.voca/instructions`, a copy of `instructions.example/`) and joins them with an empty line. The set is read at start and before every turn. A set is invalid when a file is missing, is not UTF-8 or is empty. At start an invalid set stops the agent (`scripts/up.sh agent` prints the line `инструкции не загружены`). Later the agent keeps the last valid set: an `instructions` row with `source` `last_valid` and `error` in JSONL, «инструкции: прошлый рабочий набор — …» on the page. There is no length limit.

**Skills.** A skill is a short instruction for a typical request: `skills/<name>/SKILL.md` (system skills, edited by the engineer) and `skills/agent/<name>/SKILL.md` (the agent's skills) in `VOCA_INSTRUCTIONS_DIR`; the sample is `instructions.example/skills/morning-brief/`. A `SKILL.md` starts with the frontmatter: the line `---`, the one-line `name: <name>` and `description: <description>` in this order, the line `---`; the rest is the body, not empty. The name matches `[a-z0-9][a-z0-9-]{1,39}` and equals the folder name; `agent` is taken. After `agent.md` and before the memory the agent appends the listing «[СКИЛЛЫ — тело по skill_read]» with one line «name — description» per skill: system skills first, then the agent's, each group by name; on a name clash the system skill wins; the first `[skills].max_listed` (20) are listed. The listing is part of the instruction text and its sha (the bodies are not), so adding or removing a skill or changing a name or a description reaches the next turn without a restart, like an edit of `agent.md`. A broken skill — no frontmatter, a wrong name, a description over `[skills].max_description_chars` (200), a body over `[skills].max_body_chars` (4000), not UTF-8, a folder without `SKILL.md` — is skipped and the set stays valid; a missing `skills/` means no skills. The model loads a body with `skill_read` at call time, only for a listed skill. The agent writes its own skills with `skill_write(op, name, request)`: `remove` deletes `skills/agent/<name>/` at once, without a model and without copies; `create` and `update` work only when delegation is on (the Hermes keys): the code takes a snapshot of the last `[skills].context_items` (20) items of the history with the calls and their results, the agent's tools, the taken names and, for `update`, the current file, starts one background task of the skill writer (`[skills.model]`, `glm-5.3-flash` through LiteLLM, `VOCA_LITELLM_KEY`, [0.5](#05-litellm-route)) and says «Составляю скилл: …. Скажу, когда будет готов.»; the conversation goes on. The task checks the answer's name and limits and writes `skills/agent/<name>/SKILL.md` (file 0600, folder 0700); the ready skill or the reason of a refusal is announced in a pause while a device is active, through the same queue as the task results, and the outcome goes into the history once. One task runs at a time (another request hears «Прошлый скилл ещё составляется»); `update` keeps the name and refuses when the file changed while the writer was thinking; system skills are never changed or removed; closing the session cancels the task. A new skill reaches the listing on the next turn. The route gate counts the skill commands (create, edit, remove, list) as `quick`.

**Context.** Above `[compression].threshold · [model].context_tokens` (0.60 · 16384 = 9830) estimated tokens (`len // 3`), after the agent's reply, the cloud summariser (`[compression.model]`, `glm-5.3-flash` through LiteLLM, `VOCA_LITELLM_KEY`, [README 0.5](#05-litellm-route)) retells the older turns in the background; the next turn adopts the summary in place of them and keeps the recent turns (`tail_ratio`, `tail_turns_min`), a `compaction` row is written, and that turn pays a full prefill once. The same summary also starts after `[compression].idle_hours` (4) hours without messages and once a day after `[compression].daily_at` (`04:00`, the host's local time); each is checked when a page joins and at every reply — there is no timer — and is adopted one reply later; `0` and `""` turn them off ([AGENTS.md](AGENTS.md#context-compaction)). The turn never waits for the summariser. A failed or keyless summary leaves the context as it was and writes `compaction_failed`; above `hard_limit · context_tokens` (13926) the oldest turns are still dropped until `trim_to · context_tokens` (6553) remain, with a `context_trimmed` row. Summaries are archived as `summary` rows ([AGENTS.md](AGENTS.md#context-compaction)).

**Failures.** What the user hears and sees:

- STT — «не расслышал»; LLM — «не могу ответить сейчас»; TTS — no sound, only the indicator `TTS: down`; while TTS is `down` no phrases are spoken;
- a JSONL `error` row (`component`, `recoverable`, `message`);
- retries: STT, TTS and LLM 1, connection timeout 5 s; a parse error of the main model's reply (llama-server `peg-gemma4`) is retried like a connection error, the first failure is `recoverable` and says nothing;
- a streamed main-model turn with neither text nor a tool call is asked once more by one non-streamed request with the same context, tools and settings (one retry; 5 s to connect, 20 s to read the whole answer, since llama-server sends nothing until it is done): llama-server's stream drops a malformed call such as `<|channel>call:get_time{}<tool_call|>`, while the non-streamed answer carries it as text, which runs as a text call; this rare second answer is not streamed, so its speech starts only after the whole answer; when it is empty too or the request fails, the user hears «Не получилось ответить, повторите, пожалуйста.», except in the speech about task results and Hermes questions, which stays silent and is redelivered;
- a component returns to `ok` after its first successful call;
- a series of failures does not close the session;
- STT and TTS run in two audio.cpp processes: `audio` (`:8082`) is STT, `tts` (`:8085`) is TTS; `scripts/down.sh audio` takes down only STT, `scripts/down.sh tts` only TTS.

**Page.** The rows «Компоненты» and «Инструкции агента» in «Ещё», the error line under the eye, the `voca.cards` (`state`, `task`, `tasks`, `tool`) and `voca.history` channels and the task cards ([AGENTS.md](AGENTS.md#client-channel)). After a disconnect the user did not ask for (a livekit restart, the network) the page reconnects by itself: after 1, 2, 4, 8, then every 15 s, until «Отключиться» is pressed; «Подключиться заново» on the «нет связи» screen reconnects at once while it waits. The page does not reconnect when the server removes the participant or the same device joins from another tab (`DUPLICATE_IDENTITY`, `PARTICIPANT_REMOVED`); the error line then shows «отключено сервером: <reason>». On load the page waits for «Подключиться».

**Agent restart.** The worker registers as the agent `voca` (explicit dispatch): the page's token dispatches `voca` when the room is created, and on every registration with livekit-server (start, restart, reconnect after a livekit outage) the worker checks the room `voca`. When a `user-*` participant is there and no agent is, it creates a dispatch. An agent participant whose job is not running in this worker (left over from the previous process) does not count. A dispatch for `voca` younger than 10 s means an agent is already on its way: the worker waits for the rest of that window and checks again, at most 3 times. So after `scripts/down.sh agent` / `scripts/up.sh agent`, or a livekit outage, the agent comes back to the open page by itself; every check is a `dispatch check` line in the worker log (`journalctl --user -u voca-agent` under the units, `.local/logs/agent.log` on the direct path). After a livekit outage longer than ≈ 2 min the worker gives up (`max_retry`) and the process exits; under the units ([1.5](#15-autostart)) `Restart=always` starts it again, on the direct path (`--direct`/`VOCA_NO_SYSTEMD=1`) nothing restarts it. Run one worker per livekit-server: two workers registered as `voca` against the same server (for example a worktree stand next to the base one) both check the room and can bring two agents. The conversation survives the restart: the new job lifts it from the session store. `agent/.venv/bin/voca archive search <query>` searches every reply in it (FTS5 syntax, `word*` for other word forms).

**Events.** New `kind`s: `instructions`, `context_trimmed`, `client` (`seq`, `client_e2e_ms`, `speech_ms`), `compaction`, `compaction_failed`, `compaction_blocked`, `memory_loaded`, `memory_updated`, `memory_failed` (`reason` `changed` since VOCA-73), `skill_skipped` (`skipped`: a list of `path`, `reason` — the skipped skills; written at start when the list is not empty and at every change of the list, an empty list included), `skill_started` (`op`, `name`), `skill_written` (`op`, `name`, `ms`), `skill_failed` (`op`, `reason`: `no_key`, `timeout`, `connection`, `http_*`, `error`, `empty`, `length`, `refusal`, `invalid`, `taken`, `changed`, `write`, `cancelled`; `ms`), `skill_removed` (`name`); new fields of `error`.

**Phone.** The phone must be in the tailnet: the Tailscale app is on and signed in to the same tailnet; a cellular network works. The stand runs with the three values of the `voca.priney.com` block in `.env` ([0.1](#01-repository-and-launch), «Route `voca.priney.com`»). On the phone open `https://voca.priney.com/?device=phone`, press «Подключиться» and allow the microphone: HTTPS gives the browser a secure context. The room `voca` takes one page at a time: press «Отключиться» before connecting from another device. Signaling goes through Traefik (`/rtc`), media go directly over the tailnet to `VOCA_LIVEKIT_NODE_IP`: UDP 7882; without UDP livekit-client falls back to TCP 7881 on the same address, and the route does not change. `journalctl --user -u voca-livekit` (on the direct path `.local/logs/livekit.log`) shows what was used (`connectionType`); Chrome on a tailnet Mac was seen on TCP 7881 over IPv6 although UDP 7882 was offered ([bench/report_g6.md](bench/report_g6.md) § 12). If the page does not connect, check Tailscale on the phone and `scripts/check-rtc.sh https://voca.priney.com`. To install the page on the home screen: in Safari on the iPhone open `https://voca.priney.com/?device=phone`, «Поделиться» → «На экран Домой»; the VOCA icon opens the page full screen without the browser bar, and the device name `phone` is kept (the icon opens the address it was added from, `?device=phone`; the manifest has no `start_url`); «Подключиться» and the microphone permission work as in the browser. `sw.js` caches nothing, so the page does not open without the network.

**G6 (end-to-end latency).** The corpus is `bench/corpus/g6_turns.txt`, 5 sessions of 6 turns per device. A new job: «Отключиться», wait for the `close` row in `.local/events.jsonl` (the room closes after 20 s), «Подключиться»; the first turn of a session is cold. The run window: `uv run --project agent python bench/report.py start --run <run>` and `… stop --run <run>`; the summary: `… summary --run <run> …`. A lever: `scripts/down.sh agent`, then `VOCA_AGENT__ENDPOINTING_MIN_DELAY=<x>` or `VOCA_AGENT__PREEMPTIVE_GENERATION=true` before `scripts/up.sh --direct agent`, then reconnect; back: `scripts/down.sh agent && scripts/up.sh agent`. The page measures `client_e2e_ms` itself (end of speech on the microphone → first agent sound in the browser, sent on `voca.metrics`, [AGENTS.md](AGENTS.md#client-channel) «Client channel»); `summary` puts it next to `e2e_latency_ms`; the difference is the network, the buffer and decoding. Sound after WebAudio (the output device latency) is not included. The result is in [bench/report_g6.md](bench/report_g6.md): G6 is not passed, bottleneck TTS TTFB — one run of 13 turns from a remote Mac in the tailnet (the engineer cut the host, phone and lever runs), `e2e_latency_ms` p50 2855 / p95 3738 ms, `client_e2e_ms` p50 3635 / p95 4681 ms, `tts_ttfb_ms` p50 938 ms.

### 1.3 Delegation

**What it is.** VOCA gives a task to an A2A agent (A2A v1.0, JSON-RPC over HTTP, `agent/src/voca/delegation/a2a.py`): `SendMessage` with `messageId` and `contextId` = the task key and `returnImmediately`, the headers `A2A-Version: 1.0` and `A2A-Extensions` with the VOCA control extension ([docs/a2a-control-v1.md](docs/a2a-control-v1.md)). It polls `GetTask` every 2 s. Beside the poll VOCA reads the steps from `SubscribeToTask` (SSE). Approvals, questions, steering and stop travel in the extension; an agent without it works by plain text, and its question becomes a question without choices. Hermes is reached through the bridge `hermes-a2a` (below), which talks to the Runs API of the profile `voca`; the bridge turns `messageId` into `Idempotency-Key`, so a repeated key gives the same run. The task is written before the request is sent, so a repeated key gives the same task and no second run. The voice tool `delegate` and `voca bench delegate` drive the core.

**Agents.** Without `[[delegation.agents]]` in the config there is one agent `hermes`: card `<VOCA_HERMES_URL>/.well-known/agent-card.json`, JSON-RPC `<VOCA_HERMES_URL>/a2a`, key `VOCA_HERMES_KEY`. With the list, each entry is `name`, `card_url`, `token_env` (the name of the environment variable with the key) and an optional `url`; the first entry is the default. At the start of a job VOCA reads each card for the JSON-RPC address and the description; an agent without its key, or without a card and without `url`, is off with a warning. The task remembers its agent (`agent` in `tasks`, `NULL` — the first one). With two or more agents `delegate` gets the argument `agent` and its description lists the agents; with one agent the tool and the prompts are as before.

**Progress.** Every open task (given by `delegate`, by the work route or carried on by `recover`) has one stream of `SubscribeToTask`; each step is a `statusUpdate` with the step in `metadata` of the extension. VOCA keeps five kinds of events — `tool.started`, `tool.completed`, `subagent.start`, `subagent.complete`, `reasoning.available` — with a preview of at most 200 characters, and only the last 20 steps of a task. `list_tasks` gives an open task the line `now` (what it does now); `task_status` gives `now`, `elapsed_s` and the steps with `ago_s`. A cut stream is reopened with `lastSeq` in the extension's `metadata`, at most once every 2 s; `TaskNotFoundError` (`-32001`) or a closed task stops the watcher. The status comes only from the poll, and a step never starts a conversation. Hermes keeps the buffer of a stream without subscribers for 300 s from the run's creation: if VOCA restarts during a task older than about 5 minutes, the bridge's stream ends with an error and the steps stop, while the status still comes from the poll.

**Needs.** `VOCA_HERMES_URL` = `https://hermes-voca.priney.com` and `VOCA_HERMES_KEY` = `API_SERVER_KEY` of the Hermes profile `voca`, in the environment, or `[[delegation.agents]]` in the config with each agent's key in its `token_env`; `set -a; . ./.env; set +a` before the command.

**A2A bridge.** `hermes-a2a/` is a separate uv project (Python 3.13, aiohttp and httpx): outside an A2A v1.0 server, inside a client of the Runs API of the profile `voca`. It keeps no state: the A2A task id is the Hermes `run_id`, and the client's Bearer key goes to Hermes as is. Its card is `https://hermes-voca.priney.com/.well-known/agent-card.json`, JSON-RPC `https://hermes-voca.priney.com/a2a`; it declares the VOCA control extension ([docs/a2a-control-v1.md](docs/a2a-control-v1.md)) and passes the Hermes approval and question fields as they are, VOCA cleans them. On the host it runs as the user unit `voca-hermes-a2a.service` on `172.20.0.1:8644` (upstream `http://172.20.0.1:8643`) from `~/Apps/voca-hermes-a2a/`; a Traefik router of `hermes-voca.yml` sends `/a2a` and `/.well-known/agent-card.json` to it, and `/health` and `/v1/*` still go to Hermes. `scripts/hermes-a2a.sh install` copies the committed `hermes-a2a/` to the host (`VOCA_HERMES_A2A_SSH`, default `pi`; `VOCA_HERMES_A2A_DIR`, default `Apps/voca-hermes-a2a`), installs it with `uv`, writes and restarts the unit, installs the route (a copy of the file before the bridge is kept once in `~/Apps/voca-hermes-a2a-route.before.yml`) and waits for `/health`; `scripts/hermes-a2a.sh status` checks the unit, the revision, `/health`, the route's sha256 and the public card, exit 1 on any failure; `scripts/hermes-a2a.sh uninstall` removes the unit, returns the route and deletes the directory. The unit and route texts are in `hermes-a2a/deploy/`.

**Hermes profile `voca`.** Delegation goes to a separate Hermes profile `voca`: an empty profile, not a clone, with its own gateway (a user service) and API server on port 8643, its own `API_SERVER_KEY`, behind `https://hermes-voca.priney.com` (Cloudflare DNS-only A record, Traefik, tailnet-only, like [0.4](#04-hermes-preflight)). From scratch, after the profile run `scripts/hermes-a2a.sh install`, then `scripts/hermes-a2a.sh status`. Its `config.yaml` sets `approvals.mode: manual` (the default `smart` lets an LLM guardian approve by itself), `approvals.unattended_mode: deny`, `approvals.timeout: 300`, `command_allowlist: []`, `terminal.backend: local`, and only the MCP server `mypi` (its own write token). The model and its provider are the main profile's. Secrets (the provider key, the mypi token, the API key) are in the profile's `.env` and referenced as `${env:…}`. Why: the main profile's `command_allowlist` holds a permanent «recursive delete» approval, so `rm -r` ran there without asking (the VOCA-31 stand below). `/v1/models` of this profile lists the model id `voca`. Host, profile and Traefik details, and how to remove the profile, live in the owner's deployment documentation.

**CLI.** `agent/.venv/bin/voca bench delegate "<text>"` — a new key `cli-<uuid>`, printed first, then every state change (`<key> <status> <run_id>`), then `result:` or `error:`. Other forms:

- `--key K "<text>"` — the same task again;
- `--recover` — carries every open task to its end and lists the undelivered ones; only `cli-*` tasks are marked delivered;
- `--timeout S` — a deadline for this run;
- `--approve once|deny --key K` — answers a pending approval;
- `--agent NAME "<text>"` — gives the task to that agent of `[[delegation.agents]]`;
- `--answer TEXT --key K` — answers a waiting question (`answer: отправлено`; no question — exit 1);
- `--steer TEXT --key K` — adds text to a running task (`steer: отправлено`; not running — exit 1);
- `--cancel --key K` — cancels the task and prints its outcome.

Exactly one form at a time; `--approve`, `--answer`, `--steer` and `--cancel` need `--key`. A `waiting_answer` task prints its `question:` and `choices:`.

Exit codes: 0 succeeded, 1 failed or unavailable, 2 usage, config or missing variables, 130 interrupted.

**States.** `queued` → `running` → `succeeded` | `failed`, plus `waiting_approval` (Hermes asks to approve a dangerous command: `description`, `command`, `choices` are printed), `waiting_answer` (Hermes asks the user a question: `clarify` in `pending_controls` while the run is `running`; VOCA keeps the question without the «Reply "skip"…» line and the « (Recommended)» mark) and `unknown` (Hermes canonical mode; the bridge calls `resolve-unknown` itself and reports the task as working). Failure reasons: `unavailable` (the request was refused: no connection, HTTP 4xx (401 for a wrong key) or 503, `UpstreamRejected` (`-32102`: Hermes refused with 4xx, 429 or 503); an unknown outcome — a read timeout, a cut connection, 5xx other than 503 — is retried once with the same key), `timeout` (`[delegation].run_timeout` passed: VOCA sends `CancelTask` (the bridge sends `/stop` to Hermes), waits 30 s for a final status; `completed` within that time still counts), `cancelled` («отменено пользователем»: `cancelled` after a VOCA `CancelTask` on the user's request — the tool `cancel_task` or the card's button), `interrupted by gateway restart` (`cancelled` without a VOCA `CancelTask`), `lost` (`-32001` TaskNotFoundError: Hermes 404 behind the bridge), `lost before launch`. The column `stop_reason` (`user`|`timeout`) of `tasks` says why VOCA sent `CancelTask`, so a restart still maps `cancelled` to the right reason; schema migration 1 → 2 adds it and sets `timeout` on rows already stopped. Transitions between `running`, `waiting_approval`, `waiting_answer` and `unknown` go both ways.

**Hermes questions.** There is one `question` event per `prompt_id`; a new question of the same call gives a new event. The main model retells the questions one by one, after the results of the same pass, with `tool_choice` none and without a `delivery_` pair. The event is closed (`resolved`) when the task leaves `waiting_answer`; after a restart an open question is spoken again. Only the code answers Hermes: a `SendMessage` into the task with the extension's `data` part `{"kind": "clarify", "request_id", "answer"}` through the delegation service, which the bridge sends as `POST /v1/runs/{id}/clarify` with exactly `{"request_id", "execution_generation", "answer"}`; `NotSteerable` (`-32101`: 409 or `already_resolved`) leaves the question open. While a task waits for an answer and its question is the agent's latest utterance (heard as the question, its repeat or its reminder, with no assistant reply, tool call or tool output after it in the context (user messages and livekit's configuration records, such as the one a started session appends, do not count), and no code phrase — every phrase the code speaks itself, the delegate acknowledgement and the model load and unload phrases included, goes through one path that records it), every reply goes to the decision model's question `answer` (`[decision].sorter_answer_instructions`, `sorter_answer_criteria`; the Hermes question and «Варианты: …», when it has choices, as the agent's last phrase) with three choices. `answer` at a confidence of at least `[decision].answer_threshold` (0.7): the whole reply goes to `/clarify`, the code says «Передал ответ.», puts the reply and a `steer_task` call with its output into the context and the archive and logs `routed` with `answered`; the main model is not called on that turn. `answer` with a confidence from `[decision].answer_check_low` (0.3) up to the threshold: a second check by a side call of the main model (the Hermes question, the choices and the reply; no tools, temperature 0, 8 s) that must answer exactly one JSON `{"choice": "answer"|"ask"|"other"}`; `answer` goes to `/clarify` as above, `ask` is explained as below, anything else, a timeout or an error is `other`; an `answer_check` row records it. After the check the question must still be the latest utterance and still open, and every answer the code sends carries the `request_id` it was classified against: `DelegationService.steer` refuses when the task's open question differs, so a stale reply never answers another question. `ask` (a question about the question itself) at the threshold confidence: a side call of the main model (the task, the question, the choices and the reply; no tools, 20 s) explains the question or says it does not know, and the agent says the explanation, or «Не знаю, Hermes этого не пояснил.» on a failure, and «Hermes спрашивает: …» with the question; the reply and that phrase go into the context and the archive, `routed` with `explained`; Hermes keeps waiting. `other`, a confidence below the threshold, a failure or timeout of the decision model, a failed `/clarify`, or no decision model (`[decision].enabled = false`): an ordinary turn of the main model; the question stays open and after the first such turn, once it has been heard, the code repeats it once by itself, without the main model: it waits until that turn's reply is over and `[agent].event_silence_s` of silence has passed, says «Hermes спрашивает: …» with the choices and, when it played to the end and no other code phrase was said meanwhile, puts it into the context and the archive as a marked assistant message (`question_reminded`). A reply while the question is not the latest utterance (something else was said after it, or it has not been heard yet) is such an ordinary turn without the `answer` question. `steer_task` never answers a waiting task. While a task waits for an answer, a gate decision `work` becomes `steer`, and a reply the sorter calls noise is kept for the `answer` question and dropped after it unless it is `answer` or `ask`, without a reminder. The question's assistant item carries the mark `voca_question` (`[task, request_id]`) in its `extra`, so the rule holds after a reconnect: the restored context still ends with the question. With several waiting tasks the reply goes to the question in the last assistant item. A refusal spoken on a component error («не могу ответить сейчас») counts as a code phrase. After `[delegation].answer_timeout_s` (300) VOCA answers «Пользователь не ответил.» and tells the user nothing; on an error it retries at the next poll; a late answer while the task is `running` goes to `/steer`.

**Approval in `session_authority` mode.** Hermes in canonical `session_authority` mode (the `voca` profile, Hermes `3cbe7b1`) returns `approval: null` and puts the request into `pending_controls` (`kind: approval`, `prompt_id`, `execution_generation`); the bridge takes the first such entry; VOCA answers with the extension's `data` part `{"kind": "approval", "request_id", "choice": "once"|"deny"}`, and the bridge sends `POST /v1/runs/{id}/approval` with exactly `{"request_id": <prompt_id>, "execution_generation": <int>, "choice"}`; without `pending_controls` it reads `approval` and sends `{"request_id", "choice"}`.

**Task file.** `[delegation].path`, default `~/.voca/tasks.sqlite3` (`VOCA_DELEGATION__PATH`), tables `tasks`, `events` and `steps` (schema 7); details in [AGENTS.md](AGENTS.md#agent-config). An `events` row is an approval request, a Hermes question, a result or a failure of a task, with `state` (`arrived` | `mentioned` | `essence` | `closed`; since VOCA-61 the code no longer sets `mentioned` or `essence`: the values stay in the schema so older rows read, and an event goes `arrived` → `closed`), `created_at` (the arrival time) and `danger` on a request (written only on arrival, by the rule); there is one event per task, kind and `request_id`; a request or question event is closed (`resolved`) when the task leaves it, or `denied` at once when the user denies it by voice or with the button, a result event when the task gets `delivered_at`.

**Voice.**

- `delegate` puts the task with the key `tool_call_id`, and the agent itself says at once «Поручил Hermes: «<task text, up to 300 characters>». Сообщу результат.», so the user hears what was sent (a misheard name can be corrected right away). The phrase goes into neither the context nor the archive: the model sees only the `delegate` call and its output, otherwise it copies the phrase into its own replies and the user hears it twice. The tool output is `{"id", "event": "submitted"}` with `reply_required=False`, so the model says nothing of its own on that turn; if the acknowledgement could not be scheduled (no session, or the session is closing), the agent logs a warning and the model is asked to reply instead; if Hermes is not configured (`VOCA_HERMES_URL`/`VOCA_HERMES_KEY`), the task file did not open or Hermes refused, it answers «Делегирование сейчас недоступно», and the refusal is not spoken again.
- The main model speaks of results and failures in its own words: the agent calls `generate_reply` with a one-turn service record (a fixed text and the JSON of the events in the form of `list_notifications`, except that `result` is the whole result with whitespace collapsed, up to 2000 characters (`EVENT_RESULT_LIMIT`), not 300, cut at the last sentence end, or at the last word boundary when that sentence end keeps under half of 2000, `tool_choice="none"`). The model names the substance of a result — numbers, names, conclusions — in one to three short phrases and says a short result as it is (VOCA-79). The record goes into neither the context, nor the archive, nor the snapshot; the reply that played goes into the context, the archive and `voca.history` like any answer. All waiting results and failures go into one record and are mentioned in one phrase; the full text is in the card.
- Whatever was played, the delivery also puts the whole result into the model's context once per task: a `delegate` call with the task text and its output `{"status", "result" | "error", "detail"}` (the full result, or the failure reason with the raw error), just before the reply. It is kept in the session snapshot and survives a restart, but it is not an archive row, so `voca archive search` still finds one delivery reply per result.
- The reply waits for an active device and for `voca.history` sent to it. If an event came while the agent was thinking or speaking, the reply sounds right after the end of that answer; otherwise after `[agent].event_silence_s` (1.5 s) in which neither the user nor the agent speaks, and any change of their state or any final transcript starts the pause again. The reply never cuts into anyone's speech; waiting approval requests go into the same record, ahead of results.
- Interruption: a reply closes all its results and failures only if it played to the end without an interruption and something was heard. Otherwise the result goes back into the queue and is spoken again in full when the session is idle (the user's speech and the agent's answer are over), after a 2 s pause if nothing was heard and nobody interrupted, and after `[agent].event_silence_s` of silence if the reply was interrupted; there is no limit of repeats. `delivered_at` and «озвучено» on the card appear only after a reply that played to the end. If a reply was interrupted before its first sound, the archive and the history do not have it; the card and the model's context keep the full result, once. If the main model did not answer, the events stay open, and the reply is repeated after the user's next speech or the model's next answer.
- No client: the result waits for the next «Подключиться»; when the active device leaves, delivery stops until a page presses «Активировать здесь» (`voca.claim`) or a page connects while none is active.
- Restart: a new job delivers what was not delivered and, through `recover()`, carries open tasks to their end, abandoned `cli-*` tasks included.
- Risk: if the process dies between the playout and writing `delivered_at`, the result is spoken again.

**Work route.** A reply the sorter routes to `work` (1.1 «Work route») is delegated by the code: it waits `[agent].action_silence_s` of user silence (when the user speaks again the reply goes into the context without an answer, `routed` with `deferred`, and glues to the next reply), then creates the task with the key `route_<uuid4 hex>` (also its `Idempotency-Key` and `session_id`), `text` = the user's words and `input` = the words, up to three last user/assistant pairs of the context («Контекст разговора:», without summaries and tool calls) and the open tasks («Открытые поручения:», «- id — text — status»). Hermes gets `input`, on the first request, its retry and every relaunch after a restart; the column `input` of `tasks` keeps it (schema 3 → 4). Only after the run id the code says a phrase of the pool «Взял, передал агенту.», «Поручил, сообщу, когда будет готово.», «Передал Hermes, он уже работает.», «Хорошо, агент взялся, расскажу о результате.», never the same twice in a row; when Hermes refuses, «Не получилось поручить: Hermes сейчас недоступен.», and the refusal is marked delivered. The reply and a `delegate` call with `{"task": <words>}` and its output (`{"id", "event": "submitted"}` or `{"id", "error": "Делегирование сейчас недоступно"}` with `is_error`) go into the context and the archive, so the next reply does not glue to it; the phrase goes into neither. A `routed` row records it (`delegated` or `failed`).

**Tools.** Besides `delegate` the model has four delegation tools (and `unload_models`, `load_models`, `mute_microphone`); it neither reads, approves nor denies a request: the agent reads requests in the notification stream (Voice approval below), and the buttons answer from the page. The tools carry no request text.

- `list_tasks()` — `{"tasks": [...]}`: every open task by creation time, then up to 5 latest finished ones; each `{"id", "text"` (up to 60 characters)`, "status"}` plus `"result"` (up to 300 characters, cut at a sentence boundary) for `succeeded`, `"error"` (the spoken reason) for `failed`, `"approval": "denied"` for a task whose request the user denied, `"question": {"question", "choices"}` for a `waiting_answer` task; a waiting task is just `waiting_approval`.
- `list_notifications()` — `{"notifications": [...]}`: the events that are not closed, by arrival time; each `{"id"` (a string)`, "task", "kind", "state", "age_s", "text"` (up to 60 characters)`}`, plus `"danger"` (`low` | `medium` | `high`) for `approval`, `"question"` and `"choices"` for `question`, `"result"` (up to 300 characters) for `result`, `"error"` for `failure`. The level comes from the table `delegation/danger.py` by the Hermes description; an unknown description is `high`.
- `cancel_task(id?)` — `CancelTask` (the bridge sends `/stop` to Hermes) with the reason `user`, waits up to 30 s for a final status (like the deadline), then the task's view `{"id", "status", "error" | "result"}`; a run that completed before the stop stays `succeeded`. The cancel sets the outcome itself and marks the task delivered, so it is not spoken. If the cancel is cut short (a restart during the window), the task's watcher settles it the same way: it keeps polling with the reason `user` instead of the deadline, takes the final status as `cancelled`, marks it delivered, and after 30 s without a final status sets `failed`/`cancelled` itself.
- `steer_task(text, id?)` — only for a `running` task: `/steer` (`POST /v1/runs/{id}/steer` `{"input": text}`, through `DelegationService.steer_running`, which refuses a task that became `waiting_answer` meanwhile instead of answering it); answers `{"id", "event": "steered", "accepted": true}`; the task's state does not change. A `waiting_answer` task (named by `id`, or the only open one besides others that are not running) gives the error «Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент передаёт сам и сам повторит вопрос. Ты не вызывай ни delegate, ни steer_task: скажи только, что агент сейчас повторит вопрос Hermes»: the agent answers Hermes itself, and the refusal re-arms the code's repeat of that question when the user has already heard it, so after the model's reply the question is spoken again and becomes the latest utterance.
- `id` is the task's `tool_call_id`; a unique prefix is accepted; without `id` the only matching open task is taken. Errors are honest tool errors: «Нет такого поручения», «Неясно, какое поручение: назовите id из list_tasks», «Поручение уже завершено», «Поручение сейчас не принимает уточнений», «Ничего не отправлено, Hermes всё ещё ждёт ответа: ответ на его вопрос агент передаёт сам и сам повторит вопрос. Ты не вызывай ни delegate, ни steer_task: скажи только, что агент сейчас повторит вопрос Hermes», «Не удалось связаться с Hermes».

**Facts in the context.** Every delegation event the model did not cause itself is put into its context as a pair `function_call` + `function_call_output` with the name of a real tool (livekit drops pairs of unknown tools when a context is restored): the result is `delegate` (above), everything else, a voice denial included, is `list_tasks` with the output `{"id", "event", "by": "voice"|"button"|"hermes", …}`.

| `event` | When | Extra fields |
| --- | --- | --- |
| `approved` | voice (the notification stream) or the button | `request`, `итог` «разрешён голосом» (voice) |
| `denied` | voice (the notification stream) or the button | `request`, `итог` «отклонён голосом» (voice), `note` (repeating needs a new `delegate`) |
| `approval_failed` | the voice answer did not go through (`is_error`) | `error` |
| `approval_expired` | Hermes refused by itself (`by: hermes`) | |
| `cancelled` | the card's «Отменить задачу» | `status`, `error` \| `result` |

The pairs are kept in the session snapshot and survive a restart; they are not archive rows (like the result pair of VOCA-33). A fact goes in before the agent's reply. The model's own tool calls reach the context and the archive as usual.

**Voice approval.** Requests do not enter the conversation: the code announces and reads them in a notification stream, and the main model only sees the outcome as a fact.

- Notice: a request that arrives is announced by the code in a pause, with the fixed phrase «Hermes просит разрешения.» («…, запросов N.» when several wait), through `say` outside the context; nothing goes into the context. An interrupted notice is said again. The reminder `[delegation].approval_reminder_s` (60 s) before `approval_timeout_s` (300 s) is the same phrase, once; 0 turns it off.
- Entry: while requests wait, the sorter asks `kind` and `read` («does the user ask to read the notifications?», `read`/`other`) on every reply; `read` opens the stream and the reply goes neither to the main model nor into the context, unless the same call answers `route` with `work` at a confidence of at least `[decision].route_threshold`: then the reply is delegated (1.1 «Work route»). A reply glued to a fragment is not asked `read`: it goes to the main model.
- Reading: the code reads the requests one by one by a template from the request's fields: «Запрос 1 из 2. По поручению «<task, up to 60 characters>» Hermes просит: <description>. Разрешить?» (without the first sentence for one request); the command is not read aloud (it is on the card).
- Answers: in the stream every reply gets one `POST /v1/systemone` with only the question `stream` (`approve`, `deny`, `next`, `repeat`, `ask`, `exit`, `other`) against the phrase the stream said last; the reply never enters the context. `approve` and `deny` act only with a confidence of at least `[decision].threshold_low|medium|high` (0.45/0.50/0.59; high raised from 0.50 to 0.59 in VOCA-61: «Команда безопасная.» got `approve` 0.582) by the request's danger level, below it the code says «Не понял. Разрешить?»; the other answers act at any confidence.
- «Да» counts only after the reading of that request played to the end (not interrupted); otherwise the request is read again. A `high` request asks once more, «Точно разрешить: <description>?», and the second «да» approves.
- Silence: before the answer goes to Hermes the agent waits `[agent].action_silence_s` (0.5 s) of user silence; speech that resumes drops the reply without action, the next one decides.
- Answer: `approved` or `denied` (`by: voice`, `request`; `note` on a denial) goes into the context as a fact, and the code says «Разрешил.» / «Отклонил.» and reads the next request or closes with «Запросов больше нет.» («Возвращаюсь к разговору.» when requests remain, such as a skipped one or one that came during the stream). When the answer does not reach Hermes, the fact `approval_failed` goes into the context and the code says «Запрос уже снят.» (the request is no longer active) or «Не получилось передать ответ Hermes, ответьте кнопкой на экране.» (a Hermes error) before moving on.
- `next` skips the request for this pass, `repeat` reads it again, `ask` sends the question with the request's fields (`ask_prompt`) to the main model in a side call (`[model]` client, 20 s, no tools) that enters neither the context nor the archive, then the code says the answer and «Разрешить?».
- Exit: the answer `exit` closes the stream with «Возвращаюсь к разговору.», `next` skips the request; both are answers of the decision model, no words are matched; `other` closes it silently and the reply goes to the main model and into the context as usual.
- Failure: with the decision model failing or off, the stream closes with «Голосом не разобрал, ответьте кнопкой на экране.»; nothing is approved or denied by voice.
- Buttons: «Да» and «Нет» on the request in the «Запросы» sheet answer it; the fact goes into the context and the code says «Разрешил.» / «Отклонил.» (an interrupted phrase is not repeated). A request answered with a button or expired leaves the stream's queue at once; when it is the request being read, the stream closes without a phrase, so the button phrase and waiting results are spoken and the next reply goes through the conversation as usual.
- Delivery: while the stream is open, no notice and no result is spoken; they wait until it closes.
- Expiry: Hermes refuses by itself after `approvals.timeout`, the task returns to `running`, and the fact `approval_expired` (`by: hermes`) goes into the context.
- Restart: a new job announces every open request once again; the reminder is armed for every open request.
- Claims: `speech/ids.py` cuts task ids (`call_…`) from the main model's speech, so an id is never read aloud; about requests, given tasks, memory and searches the main model speaks only by the tool's answer (`instructions.example/agent.md`), and the agent bench counts false claims.
- Danger: only the rule of `delegation/danger.py` sets the level; the model is not asked about it (VOCA-44: it raised the level without a reason).
- Deviation from research 2.7 and 6.3 item 7 (the engineer's decision, VOCA-34): the card shows neither the choice nor «истёк». After an answer or the expiry it is «выполняется» again. The trace of an answer is the `task` row with `approval` and the agent's reply in the archive.

**Events.** The agent writes a `task` row on every change of a task: `tool_call_id`, `status`, `run_id`, `error`, `delivered`; a delivery that did not close writes a `task` row with `interrupted` and `delivered: false`; the closing one has `interrupted: false`, `delivered: true`; an answer writes one with `approval` (`once`|`deny`) and `by` (`voice`|`button`). An `approval_stream` row is a step of the notification stream: `action` `open` (`event_ids`), `close` (`text`), `approve`, `deny`, `confirm`, `skip`, `repeat`, `ask` (with `ms` of the side call), `unclear`, `exit`, `other` (`event_id`, `text`, `move`, `confidence`, `read`, `heard`), `gone` (the request was answered with a button or expired), `failed` (`reason`), `resumed`. `approval_decision` is no longer written. The agent's answer that was heard also gives `turn` rows like a delivery. A reply about results that was heard also gives a `turn` row: `user_text` from the previous turn, `turn` not incremented; walkthroughs match it to the `task` row by `ts`. `voca bench delegate` writes nothing to `.local/events.jsonl`. Steps and their previews are not written to `.local/events.jsonl`; they live only in the task file.

**Cards.** After «Подключиться» the agent sends the page every task (a `tasks` message on `voca.cards`). The chat shows each task as a card «Поручение Hermes · <status>» with its text, placed by its creation time and updated in place. Tasks waiting for an approval or an answer show up in the «Запросы» sheet: an approval shows what Hermes asks (`description`, `command`) and «Да», «Нет» and «Отменить»; a question shows «Отменить». A button calls the agent over RPC (`voca.approve`, `voca.cancel_task`; `voca.cancel_task` answers as soon as the cancel has started, and the outcome comes as a `task` message); while the call runs the card's buttons are disabled, an error re-enables them and shows «ошибка: …», a success is shown by the next `task` message. Tasks of `voca bench delegate` show up too; they are marked delivered by the CLI. A rejoin or a new `history` does not clear the cards. Format: [AGENTS.md](AGENTS.md#client-channel).

**Stand (VOCA-31, 2026-11-16).** Against `https://hermes.priney.com` (Hermes 0.22.2) on a temporary `VOCA_DELEGATION__PATH`: a simple task went `queued` → `running` → `succeeded` in about 4 s; the same `--key` again printed the same `run_id` with one row in `tasks`; a run interrupted by Ctrl-C (exit 130) stayed `running` and `--recover` carried it to `succeeded`. First observation of `/stop`: with `--timeout 20` VOCA sent `/stop` 20.2 s after the task was created; `/stop` answered `200` with `status: stopping` (not a final status); the run became `cancelled` about 0.5 s later (a direct probe), and the task saw it on the first poll of the 30 s window, 2 s after `/stop`: `failed`, `error: timeout`. Approval probe: the task «create `/tmp/voca-approval-once` with `a.txt` and remove it with `rm -r`» never reached `waiting_for_approval` — Hermes ran `rm -r` without asking and the run ended `completed` (`pending_controls` empty, `approval` null); there was nothing to answer there. On the `voca` profile (`https://hermes-voca.priney.com`, Hermes `3cbe7b1`) the `rm -r` task reached `waiting_approval`, and both answers went through `voca bench delegate --approve` from a second process: `once` — the run ended `succeeded` and the directory was removed; `deny` — the run ended `succeeded` with the command not run and the directory kept.

**Stand (VOCA-35, 2026-11-16).** Against `https://hermes-voca.priney.com` (Hermes `3cbe7b1`) on a temporary `VOCA_DELEGATION__PATH`: a simple task created the directory `/tmp/voca-approval-once` with `a.txt`, `queued` → `running` → `succeeded`; the task «`rm -r` that directory» gave `waiting_approval` with `description` «delete in root path» and `command` `rm -r /tmp/voca-approval-once` (choices once/deny/session/always); the answer `once` → `running` → `succeeded`, the directory is gone; on the second directory `/tmp/voca-approval-deny` the answer `deny` → `succeeded` with the command not run, one approval request and no repeat, the directory stays. In this probe `voca bench delegate --approve` still read only `approval` and printed «запрос подтверждения не активен», so both answers were sent to `POST /v1/runs/{id}/approval` directly; the CLI path was fixed in VOCA-31 and checked on this profile (the paragraph above).

**Stand (VOCA-34, 2026-11-17).** Against `https://hermes-voca.priney.com` (Hermes `3cbe7b1`) on a temporary `VOCA_DELEGATION__PATH`: L1 — an interrupted `rm -r` task of `voca bench delegate` reached `waiting_approval` under the agent's `recover()`, the announcement played whole (a `task` row with `announced: true`, `interrupted: false`), `--approve once` → `running` → `succeeded`, the result was spoken once and the directory is gone; the first run found audio.cpp answering HTTP 500 for „“, fixed by the quote mapping in speech preparation. L2 — a task already in `waiting_approval` when the client joined was announced first; `--approve deny` → `succeeded`, the directory stays. L3 — after `scripts/down.sh agent` `.local/logs/agent.log` has no «Task was destroyed but it is pending», «delivery failed» or «delegation task failed».

### 1.4 Model memory

**What it is.** The agent's four models can leave memory and come back without taking the stand down: `llm` (the main llama-server), `decision` (the decision llama-server), `asr` and `tts` (two audio.cpp processes). `llm` and `decision` are processes: unloading stops the service with `scripts/down.sh <service>` and frees all of its VRAM and RSS; loading starts it with `scripts/up.sh <service>` (up to 120 s until `/health`). `asr` and `tts` stay inside their running audio.cpp server, `asr` in the process `audio` (`scripts/server.json`, `.local/server.json`) and `tts` in the process `tts` (`scripts/server-tts.json`, `.local/server-tts.json`): unloading is `POST /v1/tasks/unload_models` with `{"model_ids": [...]}`, loading is `POST /v1/models/load` with the model's `id`, `path`, `family`, `task` and `mode`, plus `session_options` when the entry has them (`tts` keeps `cuda_perf` this way), from the rendered config; audio.cpp accepts an explicit load only with `"ui_management": true` in the matching template ([AGENTS.md](AGENTS.md#stand)), otherwise it answers 403. A load of `asr` needs the `audio` service running (`scripts/up.sh audio`), a load of `tts` the `tts` service (`scripts/up.sh tts`). The VAD (Silero) lives in the agent's process and is not unloaded. CLI, API, the page and the voice tools all call one controller, `ModelControl` (`agent/src/voca/models/control.py`), which reads the state live every time: the pid files `.local/run/<service>.pid`, `/health` of llama-server, `GET /v1/models` of audio.cpp, `nvidia-smi` and `/proc/<pid>/status`. With the units installed ([1.5](#15-autostart)) `scripts/down.sh`/`up.sh <service>` go through `systemctl --user stop|start voca-<service>`, and `scripts/run.sh` writes the pid file.

**CLI.** `voca models [status|unload|load] [name…|all]` calls the controller directly and works without `voca web`:

```sh
agent/.venv/bin/voca models                 # the state of all four
agent/.venv/bin/voca models unload all
agent/.venv/bin/voca models load llm
```

One line per model, the fields separated by tabs: `llm<TAB>loaded<TAB>pid 4242<TAB>vram 3788 MiB<TAB>ram 2600 MiB`, `-` for a missing value. `unload` and `load` need names or `all`. Exit codes: 0 done, 1 the action failed (the error on stderr, the state on stdout), 2 usage, an unknown model or the config. `unload` and `load` write a `models` row with `by: cli` to `events.jsonl` (`VOCA_STATE_DIR`), with the error or `null`; `status` and rejected calls (code 2) write nothing. A failed write gives a line on stderr and does not change the exit code.

**API.** `voca web` (8083) serves:

| Method and path | Does |
| --- | --- |
| `GET /api/models` | the state of all four |
| `POST /api/models/unload` | unloads all four |
| `POST /api/models/load` | loads all four |
| `POST /api/models/{name}/unload` | unloads one: `llm`, `decision`, `asr` or `tts` |
| `POST /api/models/{name}/load` | loads one |

Every POST that reaches the controller writes a `models` row with `by: web` to `events.jsonl` (`VOCA_STATE_DIR`), with the error or `null`; `GET` and a 404 write nothing. A failed write does not change the answer.

The answer is synchronous: a POST returns when the action has finished (loading `llm` takes up to 120 s). Every answer has the same form:

```json
{"models": [
  {"name": "llm", "service": "llm", "loaded": true, "pid": 4242, "vram_mib": 3788, "ram_mib": 2600},
  {"name": "decision", "service": "decision", "loaded": false, "pid": null, "vram_mib": null, "ram_mib": null},
  {"name": "asr", "service": "audio", "loaded": true, "pid": 4250, "vram_mib": null, "ram_mib": 410},
  {"name": "tts", "service": "tts", "loaded": true, "pid": 4262, "vram_mib": 1864, "ram_mib": 1300}
]}
```

Codes: 200 — done, the new state; 404 — an unknown name, `{"error"}`; 502 — the action failed, `{"error", "models"}` with the state of the named models.

```sh
curl -s http://127.0.0.1:8083/api/models | jq
curl -s -X POST http://127.0.0.1:8083/api/models/unload
curl -s -X POST http://127.0.0.1:8083/api/models/decision/load
curl -s https://voca.priney.com/api/models | jq
curl -s -X POST https://voca.priney.com/api/models/load
```

**Security.** There is no authorisation, as with `/api/token`: the API is reachable only inside the tailnet, through Traefik ([0.1](#01-repository-and-launch)).

**Memory figures.** `vram_mib` and `ram_mib` are the memory of the model's process by pid (`nvidia-smi --query-compute-apps`, `VmRSS` of `/proc/<pid>/status`), in MiB. `asr` and `tts` each have their own audio.cpp process, so each shows its own pid and figures. In the example above only the `tts` `vram_mib` is measured (1864 MiB after load, [bench/report_qwen3_tts.md](bench/report_qwen3_tts.md), section 9); the other numbers are illustrative.

**Page.** The row «Модели» in «Ещё» shows «загружены N из M · X ГБ» (or «выгружены все M») and one button: «Выгрузить» when a model is loaded, otherwise «Загрузить». A press on the row opens the list of models (`загружена` with VRAM and RAM, or `выгружена`) with «Выгрузить» or «Загрузить» for each. It polls `GET /api/models` every 5 s and after every action; while a POST runs the row shows «выгружается…» or «загружается…» and the buttons are off. It needs only `voca web`, not the room.

**Voice.** The main model has two tools: `unload_models(model?)` — the agent says «Выгружаю модели.», waits until it has played, unloads and writes a `models` row; nothing more is said — and `load_models(model?)`, which returns the new state for the model to speak about. Without `model` both take all four. While `llm` is unloaded the agent does not call the main model: a reply with one of `[models].load_words` (загрузи, загрузить, загрузись, проснись; [AGENTS.md](AGENTS.md#agent-config)) loads every model («Загружаю модели, это до двух минут.», then «Модели загружены.»), any other reply gets «Модели выгружены. Скажите «загрузи», чтобы я снова отвечал.» and nothing else.

**Limitation.** audio.cpp loads `asr` and `tts` by itself on the next request to them (≈1.4 s for `asr`; ≈0.7 s for `tts` was measured on Supertonic, the Qwen3-TTS figure comes from the VOCA-55 stand check), so after «выгрузи модели» by voice only `llm` and `decision` stay unloaded: the next speech brings `asr` and `tts` back.

**Later.** Unloading on idle — llama-server's `--sleep-idle-seconds` and audio.cpp's `--idle-unload-ms` — is not turned on here.

### 1.4.1 Voice control

**Microphone.** «выключи микрофон» → the agent says «Микрофон выключен.», the page mutes its track, the microphone button turns dark with a crossed-out microphone (aria-label «Микрофон выключен») and a crossed-out microphone appears under the eye; the agent hears nothing more. Only the page's button turns the microphone back on, never the voice. The flag lives in the page: it survives reconnects, «Отключиться»/«Подключиться» and «отключись», and a page reload resets it to «включён».

**Leaving.** «Отключись», exactly this one word (the agent's name before it is allowed), → the agent says «Отключаюсь.» to the end, then the page returns to «Подключиться» the way the «Отключиться» button does, with no reconnect. To come back press «Подключиться»: the conversation history arrives by itself. The agent calls the page through RPC ([AGENTS.md](AGENTS.md#client-channel)). Any other reply does not disconnect: the main model has no tool for it.

### 1.5 Autostart

**Steps**, from the repository root, once the stand runs by hand (0.1–1.1):

```sh
loginctl enable-linger "$USER"
scripts/systemd.sh install
systemctl --user enable --now voca.target
systemctl --user status voca.target 'voca-*'
```

Without linger the user's units start only at login, so after a reboot nobody logged in means no stand.

**What the units do.** Each service is a user unit `voca-<service>.service` that runs `scripts/run.sh <service>`; `voca.target` wants all seven and is wanted by `default.target`. `After=` keeps the order of `scripts/up.sh`: `livekit audio tts llm decision web agent`. A unit becomes `active` only when the service answers its health URL. A unit that dies is started again after 5 s (`Restart=always`), without a limit; `systemctl --user stop voca-<service>` stops it without a restart. Every unit is `PartOf=voca.target`: `systemctl --user restart voca.target` restarts all seven, while `systemctl --user stop voca-llm` leaves the agent running. A model unloaded through 1.4 comes back at the next start of `voca.target` or after a reboot.

**One clone.** One clone owns the units: `scripts/systemd.sh install` renders them with that clone's path and refuses when the units of another clone are installed; `scripts/systemd.sh uninstall` in that clone removes them. A clone path with a space, `%`, `|`, `\`, `&` or `$` is refused.

**up.sh and down.sh.** In the clone whose units are installed, `scripts/up.sh <service>` runs `systemctl --user start voca-<service>` and `scripts/down.sh <service>` runs `systemctl --user stop voca-<service>`; in any other clone they start and stop through `nohup` as before. A one-off `VOCA_*` override cannot reach a unit, so `scripts/up.sh` refuses and names the variables, `.env` and `--direct`. `scripts/up.sh --direct <service>` (or `VOCA_NO_SYSTEMD=1`) starts it through `nohup`; stop the unit first with `scripts/down.sh <service>`, and the same `scripts/down.sh` stops the direct process.

**Logs.** `journalctl --user -u voca-<service>`; journald rotates them. The old `.local/logs/*.log` are not deleted and grow only on the direct path. livekit-server logs at `info`.

**Update.** After a merge into `main`, in the clone whose units are installed (the one that ran `scripts/systemd.sh install`):

```sh
scripts/update.sh
```

It fast-forwards `main` to `origin/main`, builds as in [1.1](#11-agent), checks the downloads, reinstalls the units when their template changed, restarts `voca.target` and checks every service's health and `scripts/check-rtc.sh`. It refuses on a dirty tree, on a branch other than `main` and in a clone whose units are not installed (`scripts/systemd.sh install`). A failure before the restart returns the clone to the previous SHA and builds it again; the services keep running. After the restart the agent comes back to the open page by itself, see [1.2](#12-product-pipeline) «Agent restart».

The script does not read `~/.voca`. Compare it with the samples and carry over the differences yourself:

```sh
diff -r instructions.example ~/.voca/instructions; diff config.example.toml ~/.voca/config.toml
```

**Boot before the tailnet.** `voca web` listens on the tailnet address from `.env`; until that address exists the unit fails and is restarted every 5 s.

**Data.** `~/.voca` holds `instructions/`, `config.toml`, `sessions.sqlite3`, `tasks.sqlite3`, `memory.md` and `memory.state.json`. Neither the scripts nor the units write there; only the agent does. `scripts/backup.sh` only reads it, and SQLite may create a `-shm` and an empty `-wal` next to a database (see Backup). The growth of `events.jsonl` is in 1.1 «Events».

**Access risks.** `/api/token` and `/api/models/*` have no authorisation and are open to the whole tailnet; livekit-server runs with the built-in keys `devkey`/`secret`. Only the tailnet limits access.

**Backup.** `scripts/backup.sh` writes a copy of `~/.voca` to `$VOCA_BACKUP_DIR/<UTC stamp>/`: `sessions.sqlite3` and `tasks.sqlite3` as snapshots taken through `sqlite3 "file:…?mode=ro" .backup`, each checked with `PRAGMA integrity_check`, plus `config.toml`, `memory.md`, `memory.state.json` and `instructions/` recursively (skills included). Not copied: `*.bak*` (in `instructions/` too), other `*.sqlite3`, `.local/events.jsonl` (`VOCA_STATE_DIR`). The 14 newest directories are kept. The source is always `~/.voca`. The main file and the `-wal` content of each database stay unchanged, so the copy is taken while the agent runs; reading may create a `-shm` and an empty `-wal`.

```sh
# in .env: VOCA_BACKUP_DIR="$HOME/Archive/voca/backup"
scripts/backup.sh
scripts/systemd.sh install
systemctl --user enable --now voca-backup.timer
systemctl --user list-timers voca-backup.timer
```

Without `VOCA_BACKUP_DIR` `scripts/backup.sh` refuses and `scripts/systemd.sh install` leaves out the timer. The timer fires once a day (`OnCalendar=daily`, `Persistent=true`: a missed run happens after the machine boots). Log: `journalctl --user -u voca-backup`. `scripts/systemd.sh uninstall` removes the timer too.

**Restore**, by hand:

1. `scripts/down.sh agent`.
2. For each database you restore, delete its `~/.voca/<db>-wal` and `~/.voca/<db>-shm`.
3. `cp -p` the files you need from `$VOCA_BACKUP_DIR/<stamp>/` to `~/.voca/`; `instructions/` with `cp -a <stamp>/instructions/. ~/.voca/instructions/`.
4. `scripts/up.sh agent`.

Check a copy before restoring it: `sqlite3 <copy>/sessions.sqlite3 'PRAGMA integrity_check'`.

## Contributing

Open an issue or a pull request. Run the checks from [AGENTS.md](AGENTS.md#checks) before sending a change.

## License

MIT, see [LICENSE](LICENSE).
