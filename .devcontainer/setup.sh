#!/usr/bin/env bash
# Runs once when the Codespace is created.
set -euo pipefail
cd "$(dirname "$0")/.."

sudo apt-get update -q
sudo apt-get install -y -q espeak-ng iproute2 >/dev/null   # espeak-ng: the demo teammates' voices (Kokoro)

python -m pip install -q --upgrade pip
# CPU-only torch first, so Kokoro does not pull the 2 GB GPU build.
python -m pip install -q torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -q -e ".[dev,modal,local]"
# Kokoro's English front end (misaki -> spaCy) pulls in spacy-curated-transformers, which breaks on current torch
# (torch.jit.script is gone) and is not needed: Saras uses the small English model. Remove it.
python -m pip uninstall -y -q spacy-curated-transformers curated-transformers curated-tokenizers || true

if [ ! -f saras.toml ]; then
  if [ -n "${SARAS_TOML:-}" ]; then
    printf '%s\n' "$SARAS_TOML" > saras.toml
    echo "saras.toml written from the SARAS_TOML secret."
  else
    cp saras.example.toml saras.toml
    echo "saras.toml copied from the example: paste your own in (see docs/codespaces.md)."
  fi
fi
touch .env && chmod 600 .env

echo
echo "Saras is installed. Next: saras attendee up   (first time: about 10 minutes)"
