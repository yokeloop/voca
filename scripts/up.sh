#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

direct=""
if [ "${1:-}" = "--direct" ]; then
  direct=1
  shift
fi
if [ "${VOCA_NO_SYSTEMD:-}" = 1 ]; then
  direct=1
fi

if [ "$#" -eq 0 ]; then
  set -- livekit audio tts llm decision web agent
fi

run_dir="$VOCA_ROOT/.local/run"
log_dir="$VOCA_ROOT/.local/logs"

fail() {
  echo "$*" >&2
  exit 1
}

overrides() {
  local line name names=()
  mapfile -t names < <("$VOCA_ROOT/scripts/run.sh" --vars "$1")
  while IFS= read -r -d '' line; do
    name="${line%%=*}"
    [ "${!name-}" = "${line#*=}" ] || printf '%s ' "$name"
  done < <(env -i HOME="$HOME" PATH="$PATH" bash -c \
    '. "$1/scripts/env.sh"; shift; for n; do printf "%s=%s\0" "$n" "${!n-}"; done' \
    _ "$VOCA_ROOT" "${names[@]}")
}

declare -A unit=()

for name in "$@"; do
  case "$name" in
    livekit | audio | tts | llm | decision | web | agent) ;;
    *) fail "неизвестный сервис $name: livekit audio tts llm decision web agent" ;;
  esac
  if [ -z "$direct" ] && "$VOCA_ROOT/scripts/run.sh" --unit "$name"; then
    unit[$name]=1
    changed="$(overrides "$name")"
    if [ -n "$changed" ]; then
      fail "$name: переопределения ${changed% } не дойдут до unit'а voca-$name — запишите их в .env или запустите напрямую: scripts/down.sh $name, затем scripts/up.sh --direct $name"
    fi
  fi
  pid_file="$run_dir/$name.pid"
  if [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null; then
    fail "$name уже запущен (pid $(cat "$pid_file"))"
  fi
  "$VOCA_ROOT/scripts/run.sh" --check "$name" || exit 1
done

mkdir -p "$log_dir" "$run_dir"
started=()

for name in "$@"; do
  if [ -n "${unit[$name]-}" ]; then
    started+=("$name")
    if ! systemctl --user start "voca-$name.service"; then
      echo "$name не поднялся под unit'ом voca-$name; последние строки journalctl --user -u voca-$name:" >&2
      journalctl --user -u "voca-$name.service" -n 20 --no-pager >&2 || true
      "$VOCA_ROOT/scripts/down.sh" "${started[@]}" >&2
      exit 1
    fi
    echo "$name up (pid $(cat "$run_dir/$name.pid"), unit voca-$name)"
    continue
  fi
  log="$log_dir/$name.log"
  nohup "$VOCA_ROOT/scripts/run.sh" "$name" >>"$log" 2>&1 </dev/null &
  pid=$!
  started+=("$name")
  if ! "$VOCA_ROOT/scripts/run.sh" --wait "$name" "$pid"; then
    echo "последние строки $log:" >&2
    tail -n 20 "$log" >&2
    "$VOCA_ROOT/scripts/down.sh" "${started[@]}" >&2
    exit 1
  fi
  echo "$name up (pid $pid)"
done
