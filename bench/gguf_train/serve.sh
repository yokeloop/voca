#!/usr/bin/env bash
# VOCA-99: the stand's llama-server with the bolt-e4b profile, an own alias and an optional LoRA-GGUF. Same command as scripts/llama.sh.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd -P)"
. "$root/scripts/env.sh"
. "$root/scripts/llm-profiles/bolt-e4b.sh"
alias_name="${1:?usage: serve.sh <alias> [<lora.gguf>]}"
lora=()
if [ -n "${2:-}" ]; then lora=(--lora "$2"); fi
if [ -n "$(ss -Hltn "sport = :8081")" ]; then echo "порт 8081 занят — порт llama-server" >&2; exit 1; fi
exec "$VOCA_LLAMA_BIN" -m "$model" --alias "$alias_name" \
  --jinja --host 127.0.0.1 --port 8081 \
  -c 16384 -fa on -ctk q8_0 -ctv q8_0 \
  --parallel 1 -t 2 -ngl 99 \
  "${args[@]}" "${lora[@]}"
