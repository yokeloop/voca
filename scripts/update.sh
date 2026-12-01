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
  local branch svc tool old new out state pid units_changed=0
  local -A pid_before=()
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
  if ! git diff --quiet "$old" HEAD -- scripts/systemd/ scripts/systemd.sh; then
    units_changed=1
    scripts/systemd.sh install || rollback
  fi

  for svc in "${order[@]}"; do
    pid_before[$svc]="$(systemctl --user show -p MainPID --value "voca-$svc.service")"
  done
  systemctl --user restart voca.target || fail "systemctl --user restart voca.target не удался; клон уже на $new"

  for svc in "${order[@]}"; do
    state=""
    pid=0
    if scripts/run.sh --wait "$svc"; then
      state="$(systemctl --user show -p ActiveState --value "voca-$svc.service")"
      pid="$(systemctl --user show -p MainPID --value "voca-$svc.service")"
    fi
    if [ "$state" != active ] || [ "$pid" = 0 ] || [ "$pid" = "${pid_before[$svc]}" ]; then
      echo "$svc не поднялся после рестарта" >&2
      journalctl --user -u "voca-$svc.service" -n 20 --no-pager >&2 || true
      exit 1
    fi
    echo "$svc up (pid $pid, был ${pid_before[$svc]})"
  done

  scripts/check-rtc.sh || fail "check-rtc.sh не прошёл: сервисы перезапущены на $new, проверьте маршрут (README 0.1)"
  echo "стенд обновлён до $new"
  echo "страницу переподключите вручную: «Отключиться», до 20 с, «Подключиться» (README 1.2 «Agent restart»)"
}

main "$@"
