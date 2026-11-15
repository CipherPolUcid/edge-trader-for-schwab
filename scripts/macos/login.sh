#!/usr/bin/env bash
# Edge Trader for Schwab: sign in to Schwab (python -m companion.login). Mirror of login.bat, behind a warning.
#
#   scripts/macos/login.sh              sign in
#   scripts/macos/login.sh --reauth     force a brand new sign-in
#
# Run it in a Terminal you are not recording or sharing: companion.login prints the first and last
# 4 characters of the app key. Interactive only: you paste Schwab's redirect address into it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"
PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "Run scripts/macos/setup.sh first." >&2
  exit 1
fi

cat <<'EOF'

Edge Trader for Schwab: sign in

  READ THIS FIRST. This signs in through your browser. It forces a NEW Schwab consent: always with
  --reauth, otherwise whenever the saved sign-in is missing or has about an hour or less left. A new
  consent writes a new sign-in into the token file and CANCELS the sign-in that other apps hold on the
  SAME app key (EzOptions, OCV's read-only Schwab history, another Edge Trader). Schwab's exact
  behaviour here has not been verified: treat the cancelling as certain, and do not test it on a key
  that EzOptions is using.

  Already signed in through EzOptions? Do not run this. Share its sign-in instead:
    1. Put  SCHWAB_ENV_FILE=/path/to/EzOptions-Schwab/.env  in Edge Trader's .env (or export it
       before scripts/macos/launch.sh). That file supplies the app key and secret.
    2. Leave SCHWAB_TOKENS_DB unset, so both apps read the same ~/.schwabdev/tokens.db.
  Edge Trader never asks for a sign-in itself: it stops polling about 2 hours before the shared one
  lapses. See the README, "macOS and OCV embedding".

EOF

if [ ! -t 0 ]; then
  echo "login.sh needs an interactive Terminal: nothing was started." >&2
  exit 1
fi
printf 'Type SIGN IN (capitals) to go on, anything else cancels: '
IFS= read -r answer || answer=""
if [ "$answer" != "SIGN IN" ]; then
  echo "Cancelled. Nothing was changed."
  exit 1
fi

umask 077     # a token file created now is readable only by you
exec "$PY" -m companion.login "$@"
