#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "использование: scripts/systemd.sh install [DIR] | uninstall" >&2
  exit 2
}

order=(livekit audio tts llm decision web agent)
default_dir="$HOME/.config/systemd/user"

other_clone() {
  local unit="$default_dir/voca-livekit.service" dir
  [ -f "$unit" ] || return 0
  dir="$(sed -n 's/^WorkingDirectory=//p' "$unit")"
  [ "$dir" = "$VOCA_ROOT" ] || fail "unit'ы VOCA установлены для другого клона ($dir): scripts/systemd.sh uninstall в нём"
}

case "${1:-}" in
  install)
    [ "$#" -le 2 ] || usage
    case "$VOCA_ROOT" in
      *[[:space:]%\|\\\&\$]*) fail "VOCA_ROOT=$VOCA_ROOT: путь с пробелом, %, |, \\, & или \$ не годится для unit'а" ;;
    esac
    [ -x "$VOCA_ROOT/scripts/run.sh" ] || fail "scripts/run.sh не исполняемый: chmod +x scripts/run.sh"
    dir="${2:-}"
    if [ -z "$dir" ]; then
      other_clone
      dir="$default_dir"
    fi
    mkdir -p "$dir"
    prev=""
    for svc in "${order[@]}"; do
      if [ -z "$prev" ]; then
        after='/^After=voca-@AFTER@\.service$/d'
      else
        after="s|@AFTER@|$prev|"
      fi
      sed -e "$after" -e "s|@VOCA_ROOT@|$VOCA_ROOT|g" -e "s|@SVC@|$svc|g" \
        "$VOCA_ROOT/scripts/systemd/voca.service.in" >"$dir/voca-$svc.service"
      prev="$svc"
    done
    cp "$VOCA_ROOT/scripts/systemd/voca.target" "$dir/voca.target"
    if [ -n "${VOCA_BACKUP_DIR:-}" ]; then
      [ -x "$VOCA_ROOT/scripts/backup.sh" ] || fail "scripts/backup.sh не исполняемый: chmod +x scripts/backup.sh"
      sed -e "s|@VOCA_ROOT@|$VOCA_ROOT|g" "$VOCA_ROOT/scripts/systemd/voca-backup.service.in" >"$dir/voca-backup.service"
      cp "$VOCA_ROOT/scripts/systemd/voca-backup.timer" "$dir/voca-backup.timer"
      backup="; копия ~/.voca: voca-backup.timer, запуск: systemctl --user enable --now voca-backup.timer"
    else
      backup="; VOCA_BACKUP_DIR не задан — voca-backup.timer не установлен"
    fi
    if [ -z "${2:-}" ]; then
      systemctl --user daemon-reload
    fi
    echo "установлено в $dir: voca.target и 7 voca-<svc>.service; запуск: systemctl --user enable --now voca.target$backup"
    ;;
  uninstall)
    [ "$#" -eq 1 ] || usage
    other_clone
    systemctl --user disable --now voca.target || true
    systemctl --user disable --now voca-backup.timer || true
    for svc in "${order[@]}"; do
      systemctl --user stop "voca-$svc.service" || true
    done
    rm -f "$default_dir/voca.target"
    for svc in "${order[@]}"; do
      rm -f "$default_dir/voca-$svc.service"
    done
    rm -f "$default_dir/voca-backup.service" "$default_dir/voca-backup.timer"
    systemctl --user daemon-reload
    ;;
  *) usage ;;
esac
