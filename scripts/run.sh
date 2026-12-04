#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "использование: scripts/run.sh [--check|--wait|--clean|--vars|--unit] <livekit|audio|tts|llm|decision|web|agent> [pid]" >&2
  exit 2
}

tcp_busy() {
  [ -n "$(ss -Hltn "sport = :$1")" ]
}

udp_busy() {
  [ -n "$(ss -Hlun "sport = :$1")" ]
}

mode=""
case "${1:-}" in
  --check | --wait | --clean | --vars | --unit)
    mode="$1"
    shift
    ;;
esac
[ "$#" -ge 1 ] || usage
name="$1"
shift
case "$name" in
  livekit | audio | tts | llm | decision | web | agent) ;;
  *) usage ;;
esac
if [ "$mode" = --wait ]; then
  [ "$#" -le 1 ] || usage
else
  [ "$#" -eq 0 ] || usage
fi

pid_file="$VOCA_ROOT/.local/run/$name.pid"

case "$name" in
  livekit)
    command=("$VOCA_LIVEKIT_BIN" --dev --logging.level info --bind 0.0.0.0 --node-ip "$VOCA_LIVEKIT_NODE_IP")
    ready="http://127.0.0.1:7880/"
    wait_s=20
    vars=(VOCA_LIVEKIT_BIN VOCA_LIVEKIT_NODE_IP)
    ;;
  audio)
    command=("$VOCA_ROOT/scripts/audiocpp.sh" audio)
    ready="http://127.0.0.1:8082/health"
    wait_s=120
    vars=(VOCA_AUDIOCPP_BIN VOCA_MODELS_DIR)
    ;;
  tts)
    command=("$VOCA_ROOT/scripts/audiocpp.sh" tts)
    ready="http://127.0.0.1:$VOCA_TTS_PORT/health"
    wait_s=120
    vars=(VOCA_AUDIOCPP_CUDA_BIN VOCA_MODELS_DIR VOCA_TTS_PORT)
    ;;
  llm)
    command=("$VOCA_ROOT/scripts/llama.sh")
    ready="http://127.0.0.1:8081/health"
    wait_s=120
    vars=(VOCA_LLAMA_BIN VOCA_LLM_PROFILE VOCA_MODELS_DIR)
    ;;
  decision)
    command=("$VOCA_ROOT/scripts/decision.sh")
    ready="http://127.0.0.1:$VOCA_DECISION_PORT/health"
    wait_s=120
    vars=(VOCA_LLAMA_BIN VOCA_DECISION_MODEL VOCA_DECISION_PORT VOCA_DECISION_THREADS VOCA_DECISION_NGL)
    ;;
  web)
    command=("$VOCA_ROOT/agent/.venv/bin/voca" web)
    ready="http://$VOCA_WEB_HOST:$VOCA_WEB_PORT/healthz"
    wait_s=20
    vars=()
    ;;
  agent)
    command=("$VOCA_ROOT/agent/.venv/bin/voca" agent start)
    ready="http://127.0.0.1:$VOCA_AGENT_PORT/"
    wait_s=60
    vars=()
    ;;
esac

check() {
  case "$name" in
    livekit)
      [ -x "$VOCA_LIVEKIT_BIN" ] || fail "VOCA_LIVEKIT_BIN=$VOCA_LIVEKIT_BIN не найден: scripts/fetch.sh"
      for port in 7880 7881; do
        if tcp_busy "$port"; then
          fail "порт $port занят — фиксированный порт livekit-server --dev"
        fi
      done
      if udp_busy 7882; then
        fail "порт 7882 занят — фиксированный порт livekit-server --dev"
      fi
      ;;
    web)
      [ -f "$VOCA_ROOT/web/dist/index.html" ] || fail "нет web/dist/index.html: pnpm --dir web build"
      [ -x "$VOCA_ROOT/agent/.venv/bin/voca" ] || fail "нет agent/.venv/bin/voca: (cd agent && uv sync --locked)"
      if tcp_busy "$VOCA_WEB_PORT"; then
        fail "порт $VOCA_WEB_PORT (VOCA_WEB_PORT) занят"
      fi
      ;;
    agent)
      [ -x "$VOCA_ROOT/agent/.venv/bin/voca" ] || fail "нет agent/.venv/bin/voca: (cd agent && uv sync --locked)"
      if tcp_busy "$VOCA_AGENT_PORT"; then
        fail "порт $VOCA_AGENT_PORT (VOCA_AGENT_PORT) занят"
      fi
      ;;
    audio) "$VOCA_ROOT/scripts/audiocpp.sh" audio --check || exit 1 ;;
    tts) "$VOCA_ROOT/scripts/audiocpp.sh" tts --check || exit 1 ;;
    llm) "$VOCA_ROOT/scripts/llama.sh" --check || exit 1 ;;
    decision) "$VOCA_ROOT/scripts/decision.sh" --check || exit 1 ;;
  esac
}

case "$mode" in
  "")
    check
    mkdir -p "$VOCA_ROOT/.local/run"
    echo "$$" >"$pid_file"
    exec "${command[@]}"
    ;;
  --check)
    check
    ;;
  --wait)
    pid="${1:-}"
    for _ in $(seq $((wait_s * 2))); do
      if curl -fsS -o /dev/null "$ready" 2>/dev/null; then
        exit 0
      fi
      if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
        break
      fi
      sleep 0.5
    done
    echo "$name не ответил на $ready за $wait_s с" >&2
    exit 1
    ;;
  --clean)
    if [ -f "$pid_file" ] && ! kill -0 "$(cat "$pid_file")" 2>/dev/null; then
      rm -f "$pid_file"
    fi
    exit 0
    ;;
  --vars)
    if [ "${#vars[@]}" -gt 0 ]; then
      printf '%s\n' "${vars[@]}"
    else
      for var in $(compgen -e); do
        case "$var" in
          VOCA_ROOT | VOCA_NO_SYSTEMD) ;;
          VOCA_*) echo "$var" ;;
        esac
      done
    fi
    ;;
  --unit)
    show="$(systemctl --user show -p LoadState -p WorkingDirectory "voca-$name.service" 2>/dev/null)" || exit 1
    grep -qxF "LoadState=loaded" <<<"$show" || exit 1
    grep -qxF "WorkingDirectory=$VOCA_ROOT" <<<"$show" || exit 1
    ;;
esac
