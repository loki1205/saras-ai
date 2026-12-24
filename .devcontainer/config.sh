#!/usr/bin/env bash
# Runs on create and on every start: puts your saras.toml in place from the SARAS_TOML secret
# (also replacing the example copy if the secret was added later).
cd "$(dirname "$0")/.."
if [ -n "${SARAS_TOML:-}" ] && { [ ! -f saras.toml ] || cmp -s saras.toml saras.example.toml; }; then
  printf '%s\n' "$SARAS_TOML" > saras.toml
  echo "saras.toml written from the SARAS_TOML secret."
elif [ ! -f saras.toml ]; then
  cp saras.example.toml saras.toml
  echo "saras.toml is the example: paste your own in (see docs/codespaces.md)."
fi
