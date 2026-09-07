#!/usr/bin/env bash
set -euo pipefail

URL='https://openf1.org/docs/#car-data'
OUT="${1:-tmp/openf1_context.md}"

command -v w3m >/dev/null || { echo 'Erro: w3m não encontrado.' >&2; exit 1; }
mkdir -p "$(dirname "$OUT")"
{
  printf 'Fonte: %s\nGerado em: %s\n\n' "$URL" "$(date -u +%FT%TZ)"
  curl -fsSL "$URL" | w3m -dump -T text/html -cols 200
} > "$OUT"

printf 'Contexto salvo em %s\n' "$OUT"
