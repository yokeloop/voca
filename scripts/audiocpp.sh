#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

fail() {
  echo "$*" >&2
  exit 1
}

usage="использование: scripts/audiocpp.sh [audio|tts] [--check]"

prepare() {
  local mode="$1"
  case "$mode" in
    audio)
      template="scripts/server.json"
      config="$VOCA_ROOT/.local/server.json"
      bin_var=VOCA_AUDIOCPP_BIN
      ;;
    tts)
      template="scripts/server-tts.json"
      config="$VOCA_ROOT/.local/server-tts.json"
      bin_var=VOCA_AUDIOCPP_CUDA_BIN
      ;;
  esac
  bin="${!bin_var}"

  mkdir -p "$VOCA_ROOT/.local"
  envsubst '${VOCA_MODELS_DIR} ${VOCA_ROOT} ${VOCA_TTS_PORT}' <"$VOCA_ROOT/$template" >"$config"

  [ -x "$bin" ] || fail "$bin_var=$bin не найден: scripts/fetch.sh"
  while read -r model; do
    [ -f "$model" ] || fail "модель $model не найдена: scripts/fetch.sh"
  done < <(jq -r '.models[].path' "$config")
  while read -r voice; do
    [ -f "$voice" ] || fail "образец голоса $voice не найден: scripts/voices/"
  done < <(jq -r '.models[].voice_presets // {} | .[].voice_ref // empty' "$config")
  port="$(jq -r .port "$config")"
  if [ -n "$(ss -Hltn "sport = :$port")" ]; then
    fail "порт $port занят — порт audiocpp_server из $template"
  fi
}

mode=""
check=""
for arg in "$@"; do
  case "$arg" in
    audio | tts)
      [ -z "$mode" ] || fail "$usage"
      mode="$arg"
      ;;
    --check)
      [ -z "$check" ] || fail "$usage"
      check=1
      ;;
    *) fail "$usage" ;;
  esac
done

if [ -n "$check" ]; then
  if [ -n "$mode" ]; then
    prepare "$mode"
  else
    prepare audio
    prepare tts
  fi
  exit 0
fi

prepare "${mode:-audio}"
case "${mode:-audio}" in
  audio) exec "$VOCA_AUDIOCPP_BIN" --config "$config" --no-ui ;;
  tts) LD_LIBRARY_PATH="$(dirname "$VOCA_AUDIOCPP_CUDA_BIN")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "$VOCA_AUDIOCPP_CUDA_BIN" --config "$config" --no-ui ;;
esac
