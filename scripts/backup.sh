#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/env.sh"
umask 077

fail() {
  echo "$*" >&2
  exit 1
}

[ -n "${VOCA_BACKUP_DIR:-}" ] || fail "VOCA_BACKUP_DIR не задан: каталог копий задаётся в .env (README 1.5 «Backup»)"
case "$VOCA_BACKUP_DIR" in
  /*) ;;
  *) fail "VOCA_BACKUP_DIR=$VOCA_BACKUP_DIR: нужен абсолютный путь" ;;
esac
case "$VOCA_BACKUP_DIR" in
  *\'*) fail "VOCA_BACKUP_DIR=$VOCA_BACKUP_DIR: путь с ' не годится" ;;
esac
command -v sqlite3 >/dev/null || fail "нет sqlite3: установите sqlite3"
[ -d "$HOME/.voca" ] || fail "нет каталога $HOME/.voca"
case "$HOME/.voca" in
  *[?#%]*) fail "$HOME/.voca: путь с ?, # или % не годится для URI file:" ;;
esac

src="$HOME/.voca"
keep=14

stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
dst="$VOCA_BACKUP_DIR/$stamp"
[ ! -e "$dst" ] || fail "$dst уже существует"
tmp="$VOCA_BACKUP_DIR/.$stamp.partial"
mkdir -p "$VOCA_BACKUP_DIR"
mkdir "$tmp"
trap 'rm -rf "$tmp"' EXIT

for db in sessions.sqlite3 tasks.sqlite3; do
  if [ ! -f "$src/$db" ]; then
    echo "нет $src/$db, пропуск"
    continue
  fi
  sqlite3 "file:$src/$db?mode=ro" ".backup '$tmp/$db'"
  [ "$(sqlite3 "$tmp/$db" 'PRAGMA integrity_check')" = ok ] || fail "integrity_check $db: не ok"
done

shopt -s nullglob
files=("$src"/*.md "$src"/*.toml)
if [ "${#files[@]}" -gt 0 ]; then
  cp -p "${files[@]}" "$tmp/"
fi
if [ -f "$src/memory.state.json" ]; then
  cp -p "$src/memory.state.json" "$tmp/"
fi
instructions=("$src"/instructions/*.md)
if [ "${#instructions[@]}" -gt 0 ]; then
  mkdir "$tmp/instructions"
  cp -p "${instructions[@]}" "$tmp/instructions/"
fi

mv "$tmp" "$dst"

ls -1 "$VOCA_BACKUP_DIR" | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}Z$' | sort | head -n -"$keep" | while read -r name; do
  rm -rf -- "$VOCA_BACKUP_DIR/$name"
done

echo "копия: $dst"
