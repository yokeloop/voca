#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "использование: scripts/hermes-a2a.sh install | status | uninstall" >&2
  exit 2
}

host="$VOCA_HERMES_A2A_SSH"
dir="$VOCA_HERMES_A2A_DIR"
unit=voca-hermes-a2a
route=/etc/dokploy/traefik/dynamic/hermes-voca.yml
before=Apps/voca-hermes-a2a-route.before.yml
local_route="$VOCA_ROOT/hermes-a2a/deploy/hermes-voca.yml"
health=http://172.20.0.1:8644/health
card=https://hermes-voca.priney.com/.well-known/agent-card.json

case "$dir" in
  "" | /* | *..* | *[!A-Za-z0-9._/-]*) fail "VOCA_HERMES_A2A_DIR=$dir: нужен путь от домашнего каталога rpi из букв, цифр, . _ - /" ;;
esac

remote() {
  ssh "$host" "$@"
}

want_sha() {
  sha256sum "$local_route" | cut -d' ' -f1
}

have_sha() {
  remote "sha256sum $route | cut -d' ' -f1"
}

case "${1:-}" in
  install)
    [ "$#" -eq 1 ] || usage
    cd "$VOCA_ROOT"
    [ -z "$(git status --porcelain -- hermes-a2a)" ] || fail "в hermes-a2a/ есть незакоммиченные изменения: ставится только закоммиченное"
    rev="$(git rev-parse HEAD)"
    git archive --format=tar HEAD hermes-a2a |
      remote "set -e; d=\"\$HOME/$dir.new\"; rm -rf \"\$d\"; mkdir -p \"\$d\"; tar -x -C \"\$d\" --strip-components=1; echo $rev >\"\$d/REVISION\""
    remote "set -e; cd \"\$HOME/$dir.new\"; export UV_PYTHON_DOWNLOADS=never; \"\$HOME/.local/bin/uv\" venv -q --relocatable --python python3.13 .venv; \"\$HOME/.local/bin/uv\" sync --locked --no-dev --no-editable --python python3.13"
    remote "set -e; d=\"\$HOME/$dir\"; rm -rf \"\$d.old\"; if [ -d \"\$d\" ]; then mv \"\$d\" \"\$d.old\"; fi; mv \"\$d.new\" \"\$d\""
    remote "set -e; d=\"\$HOME/$dir\"; units=\"\$HOME/.config/systemd/user\"; mkdir -p \"\$units\"; sed \"s|@DIR@|\$d|g\" \"\$d/deploy/$unit.service.in\" >\"\$units/$unit.service\"; systemctl --user daemon-reload; systemctl --user enable $unit; systemctl --user restart $unit"
    remote "set -e; b=\"\$HOME/$before\"; if [ ! -f \"\$b\" ]; then sudo -n cp $route \"\$b\"; fi"
    if [ "$(have_sha)" != "$(want_sha)" ]; then
      remote "cat >/tmp/hermes-voca.yml" <"$local_route"
      remote "sudo -n install -m 644 -o root -g root /tmp/hermes-voca.yml $route && rm /tmp/hermes-voca.yml"
      echo "маршрут обновлён: $route"
    fi
    remote "for i in \$(seq 15); do curl -fsS $health && exit 0; sleep 1; done; exit 1" ||
      fail "мост не ответил за 15 с: ssh $host journalctl --user -u $unit"
    echo
    echo "установлено: $unit на $host, ревизия $rev"
    ;;
  status)
    [ "$#" -eq 1 ] || usage
    code=0
    check() {
      local name="$1" out
      shift
      if out="$("$@" 2>&1)"; then
        echo "$name: $out"
      else
        echo "$name: ошибка: $out"
        code=1
      fi
    }
    check "unit" remote "systemctl --user is-active $unit"
    check "ревизия" remote "cat \"\$HOME/$dir/REVISION\""
    check "health" remote "curl -fsS $health"
    want="$(want_sha)"
    if have="$(have_sha)" && [ "$have" = "$want" ]; then
      echo "маршрут: $have совпадает с hermes-a2a/deploy/hermes-voca.yml"
    else
      echo "маршрут: ${have:-нет} не совпадает с hermes-a2a/deploy/hermes-voca.yml ($want)"
      code=1
    fi
    if url="$(curl -fsS "$card" | jq -er '.supportedInterfaces[0].url')"; then
      echo "карточка: $url"
    else
      echo "карточка: ошибка: $card"
      code=1
    fi
    exit "$code"
    ;;
  uninstall)
    [ "$#" -eq 1 ] || usage
    remote "systemctl --user disable --now $unit || true; rm -f \"\$HOME/.config/systemd/user/$unit.service\"; systemctl --user daemon-reload"
    if remote "test -f \"\$HOME/$before\""; then
      remote "sudo -n install -m 644 -o root -g root \"\$HOME/$before\" $route"
      echo "маршрут возвращён из ~/$before"
    else
      echo "копии маршрута ~/$before нет: маршрут не тронут" >&2
    fi
    remote "rm -rf \"\$HOME/$dir\" \"\$HOME/$dir.old\""
    echo "удалено: $unit на $host"
    ;;
  *) usage ;;
esac
