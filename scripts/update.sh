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

build() {
  (cd agent && uv sync --locked) &&
    pnpm --dir web install --frozen-lockfile &&
    pnpm --dir web build
}

rollback() {
  local ok=1
  if [ "$(git rev-parse HEAD)" != "$old" ]; then
    git reset --keep "$old" || ok=0
  fi
  if [ "$ok" = 1 ] && [ "$units_changed" = 1 ]; then
    scripts/systemd.sh install || ok=0
  fi
  if [ "$ok" = 1 ]; then
    build || ok=0
  fi
  [ "$ok" = 1 ] || fail "откат не удался: клон на $(git rev-parse --short HEAD), .venv и web/dist могут не совпадать с ним; рестарт не делался — соберите руками (README 1.1)"
  fail "сбой до рестарта: клон возвращён на $old и пересобран, сервисы не перезапускались"
}

main() {
  local order=(livekit audio tts llm decision web agent)
  local branch svc tool old new out units_changed=0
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

  old="$(git rev-parse HEAD)"
  git fetch origin main || fail "git fetch не удался; клон не изменён"
  git merge --ff-only origin/main || fail "fast-forward до origin/main невозможен; клон не изменён"
  new="$(git rev-parse HEAD)"
  echo "обновление $old → $new"

  build || rollback
  if ! out="$(scripts/fetch.sh --check)"; then
    grep -v '^OK ' <<<"$out" >&2 || true
    rollback
  fi
}

main "$@"
