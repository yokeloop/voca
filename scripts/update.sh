#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "использование: scripts/update.sh" >&2
  exit 2
}

main() {
  local order=(livekit audio tts llm decision web agent)
  local branch svc tool
  [ "$#" -eq 0 ] || usage
  cd "$VOCA_ROOT"

  branch="$(git symbolic-ref -q --short HEAD || true)"
  [ -n "$branch" ] || fail "HEAD отделён: scripts/update.sh работает только на ветке main"
  [ "$branch" = main ] || fail "ветка $branch: scripts/update.sh работает только на ветке main"
  if [ -n "$(git status --porcelain)" ]; then
    git status --porcelain >&2
    fail "рабочее дерево не чистое: закоммитьте или уберите изменения"
  fi
  for svc in "${order[@]}"; do
    scripts/run.sh --unit "$svc" || fail "unit voca-$svc этого клона не установлен: scripts/systemd.sh install (README 1.5)"
  done
  for tool in uv pnpm curl; do
    command -v "$tool" >/dev/null || fail "$tool не найден в PATH"
  done
}

main "$@"
