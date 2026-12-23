#!/usr/bin/env bash
# One-command setup for Linux, WSL and macOS: checks the tools, makes a virtual environment, installs Saras,
# prepares Attendee (Docker) and creates .env and saras.toml. Safe to run again.
#   SARAS_SETUP_SKIP_DOCKER=1  skip the Attendee images (CI, or no Docker yet)
#   SARAS_SETUP_SKIP_UI=1      skip building the page (needs Node.js)
set -euo pipefail
cd "$(dirname "$0")"

ok()   { printf '  ok   %s\n' "$1"; }
bad()  { printf '  MISSING  %s\n           %s\n' "$1" "$2"; MISSING=1; }
MISSING=0
# Install hints for this system
if [ "$(uname -s)" = "Darwin" ]; then
  H_PY="brew install python@3.12   (Homebrew: https://brew.sh)"; H_GIT="brew install git"; H_FF="brew install ffmpeg"
  H_DOCKER="Install Docker Desktop for Mac (docker.com) and open it. Apple Silicon: turn on Settings, General, Use Rosetta for x86_64/amd64 emulation."
else
  H_PY="Linux: sudo apt install python3.12 python3.12-venv   (or see python.org)"; H_GIT="sudo apt install git"; H_FF="sudo apt install ffmpeg"
  H_DOCKER="Install Docker Engine (docs.docker.com/engine/install) or Docker Desktop, and start it. On WSL turn on WSL integration in Docker Desktop."
fi

echo "Checking your computer"
PY=""
for c in python3.13 python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -n "$PY" ]; then ok "Python ($($PY --version))"; else bad "Python 3.12 or newer" "$H_PY"; fi
if command -v git >/dev/null 2>&1; then ok "git"; else bad "git" "$H_GIT"; fi
if command -v ffmpeg >/dev/null 2>&1; then ok "ffmpeg"; else bad "ffmpeg" "$H_FF"; fi
if [ "${SARAS_SETUP_SKIP_DOCKER:-0}" = "1" ]; then
  echo "  skip Docker (SARAS_SETUP_SKIP_DOCKER=1)"
elif command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then ok "Docker"
else bad "Docker (running)" "$H_DOCKER"; fi
if [ "$MISSING" = "1" ]; then echo; echo "Install what is missing, then run ./setup.sh again."; exit 1; fi

echo "Installing Saras"
[ -d .venv ] || "$PY" -m venv .venv
# shellcheck disable=SC1091
. .venv/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e ".[dev,modal]"
ok "installed in .venv"

[ -f .env ] || { cp .env.example .env; chmod 600 .env; ok ".env created from .env.example"; }
[ -f saras.toml ] || { cp saras.example.toml saras.toml; ok "saras.toml created from saras.example.toml"; }

if [ "${SARAS_SETUP_SKIP_DOCKER:-0}" != "1" ]; then
  echo "Preparing Attendee (the first time takes a few minutes)"
  C="docker compose -f docker-compose.attendee.yml"
  [ -e .env.attendee ] || : > .env.attendee   # compose reads it; filled in below
  $C pull postgres redis
  $C build
  if [ ! -s .env.attendee ]; then
    $C run --rm --no-deps app python init_env.py > .env.attendee.tmp && mv .env.attendee.tmp .env.attendee
    chmod 600 .env.attendee
  fi
  $C up -d postgres redis
  $C run --rm app python manage.py migrate
  ok "Attendee images ready"
fi

if [ "${SARAS_SETUP_SKIP_UI:-0}" != "1" ]; then
  if command -v npm >/dev/null 2>&1; then
    (cd ui && npm install --silent && npm run build --silent) && ok "your page is built"
  else
    echo "  skip the page: Node.js is not installed (needed once, to build it; see docs/quick-start.md)"
  fi
fi

cat <<'MSG'

Done. Next:
  source .venv/bin/activate
  saras attendee up
  saras init        # a short wizard: your accounts, one step at a time
  saras doctor      # shows what is working and how to fix what is not
MSG
