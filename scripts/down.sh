#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

if [ "$#" -eq 0 ]; then
  set -- agent web decision llm tts audio livekit
fi

run_dir="$VOCA_ROOT/.local/run"

for name in "$@"; do
  pid_file="$run_dir/$name.pid"
  if "$VOCA_ROOT/scripts/run.sh" --unit "$name" 2>/dev/null; then
    main="$(systemctl --user show -p MainPID --value "voca-$name.service")"
    if ! { [ -f "$pid_file" ] && pid="$(cat "$pid_file")" && [ "$pid" != "$main" ] && kill -0 "$pid" 2>/dev/null; }; then
      systemctl --user stop "voca-$name.service"
      if [ -f "$pid_file" ] && ! kill -0 "$(cat "$pid_file")" 2>/dev/null; then
        rm -f "$pid_file"
      fi
      if [ "$main" != 0 ]; then
        echo "$name stopped (pid $main, unit voca-$name)"
      else
        echo "$name не запущен"
      fi
      continue
    fi
  else
    if [ ! -f "$pid_file" ]; then
      echo "$name не запущен"
      continue
    fi
    pid="$(cat "$pid_file")"
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$pid_file"
      echo "$name не запущен"
      continue
    fi
  fi
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 20); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.5
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid" 2>/dev/null || true
  fi
  rm -f "$pid_file"
  echo "$name stopped (pid $pid)"
done
