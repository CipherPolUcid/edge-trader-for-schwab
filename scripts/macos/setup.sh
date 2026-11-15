#!/usr/bin/env bash
# Edge Trader for Schwab: macOS setup. Mirror of setup.bat. Run it once; running it again is safe.
#
#   scripts/macos/setup.sh
#
# Needs Python 3.11 or newer. macOS's own /usr/bin/python3 is 3.9, too old: install one with
# `brew install python@3.12`. To choose the interpreter yourself: EDGE_TRADER_PYTHON=/path/to/python3.12
# It never signs in to Schwab and never runs the tests.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"
if [ ! -f companion/__main__.py ]; then
  echo "This script has to stay in scripts/macos of the Edge Trader folder." >&2
  exit 1
fi

fail() {
  echo >&2
  echo "Setup stopped. Fix the problem above and run scripts/macos/setup.sh again; finished steps are skipped or repeated safely." >&2
  exit 1
}

# 0 when "$1" is a Python 3.11 or newer.
ok_python() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

echo "Edge Trader for Schwab setup (macOS)"
echo

PY=""
if [ -n "${EDGE_TRADER_PYTHON:-}" ]; then
  if command -v "$EDGE_TRADER_PYTHON" >/dev/null 2>&1 && ok_python "$EDGE_TRADER_PYTHON"; then
    PY="$(command -v "$EDGE_TRADER_PYTHON")"
  else
    echo "EDGE_TRADER_PYTHON=$EDGE_TRADER_PYTHON is not a Python 3.11 or newer." >&2
    fail
  fi
else
  for cand in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3.13 \
              /usr/local/bin/python3.12 /usr/local/bin/python3.11 /usr/local/bin/python3.13 \
              python3.12 python3.11 python3.13 python3 python; do
    if command -v "$cand" >/dev/null 2>&1 && ok_python "$cand"; then
      PY="$(command -v "$cand")"
      break
    fi
  done
fi
if [ -z "$PY" ]; then
  echo "Python 3.11 or newer was not found. Install it with Homebrew:  brew install python@3.12" >&2
  echo "(macOS's own /usr/bin/python3 is 3.9, too old.) Then run this script again." >&2
  fail
fi
echo "Using $PY ($("$PY" --version 2>&1))"

echo "[1/3] Creating the Python environment in .venv"
if [ -x .venv/bin/python ]; then
  if ! ok_python .venv/bin/python; then
    echo "The existing .venv uses $(.venv/bin/python --version 2>&1), older than 3.11." >&2
    echo "Delete it (rm -rf .venv) and run this script again." >&2
    fail
  fi
else
  "$PY" -m venv .venv || fail
fi

echo "[2/3] Installing the packages (schwabdev, FastAPI, uvicorn, pywebview)"
echo "      pywebview pulls in pyobjc on macOS, so this can take a few minutes."
.venv/bin/python -m pip install --quiet --upgrade pip || fail
.venv/bin/python -m pip install --quiet -r requirements.txt || fail

echo "[3/3] Creating .env for your Schwab app key and secret"
if [ -f .env ]; then
  echo "      .env already exists, left as it is"
else
  cp .env.example .env || fail
  chmod 600 .env
  echo "      Created (readable only by you). Open .env and paste your Schwab App Key and Secret,"
  echo "      or point SCHWAB_ENV_FILE at EzOptions' .env to share its keys (README, \"macOS and OCV embedding\")."
fi

echo
echo "Setup finished. Next:"
echo "  1. Put your Schwab App Key and Secret in .env  (see README, \"Your Schwab app\"),"
echo "     or share EzOptions' keys and sign-in with SCHWAB_ENV_FILE (README, \"macOS and OCV embedding\")"
echo "  2. Sign in with scripts/macos/login.sh, unless you share EzOptions' sign-in: login.sh forces a NEW"
echo "     Schwab consent, which would cancel the sign-in other apps hold on the same app key"
echo "  3. Run scripts/macos/launch.sh, then use http://127.0.0.1:8770"
echo "Every install starts empty: Edge Trader only shows what your Schwab account reports."
echo "To look around first, without Schwab:  COMPANION_PORT=8791 .venv/bin/python -m companion --demo   (Ctrl+C stops it)"
