#!/usr/bin/env bash
# Edge Trader for Schwab: start the server and open the dashboard. Mirror of launch.bat.
#
#   scripts/macos/launch.sh                 start it in the background, then open http://127.0.0.1:8770
#   scripts/macos/launch.sh --no-open       the same, without opening a browser (OCV's Trade tab frames it)
#   scripts/macos/launch.sh --foreground    run it in this Terminal: the log shows here, Ctrl+C stops it
#
# Port: COMPANION_PORT from the environment or from .env (default 8770). Logs: data/companion.log, plus
# whatever the server prints itself in data/companion.stdout.log. Stop it with scripts/macos/stop.sh.
# Start it from Terminal, not from a LaunchAgent: launchd cannot read ~/Documents (macOS privacy rules).
# To change who may frame the dashboard, set COMPANION_FRAME_ANCESTORS first (README).
set -euo pipefail

usage() {
  echo "usage: scripts/macos/launch.sh [--no-open] [--foreground]"
}

open_browser=1
foreground=0
for arg in "$@"; do
  case "$arg" in
    --no-open) open_browser=0 ;;
    --foreground|-f) foreground=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "launch.sh: unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"
PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "Run scripts/macos/setup.sh first." >&2
  exit 1
fi

# The server lets the environment win over .env, so do the same. Only the digits of that one line are read.
PORT="${COMPANION_PORT:-}"
if [ -z "$PORT" ] && [ -f .env ]; then
  PORT="$(sed -n -E 's/^[[:space:]]*(export[[:space:]]+)?COMPANION_PORT[[:space:]]*=[[:space:]]*["'"'"']?([0-9]+).*$/\2/p' .env | tail -n 1)"
fi
PORT="${PORT:-8770}"
case "$PORT" in
  *[!0-9]*) echo "COMPANION_PORT must be a number, not '$PORT'." >&2; exit 1 ;;
esac
URL="http://127.0.0.1:$PORT"

LSOF="$(command -v lsof || true)"
[ -n "$LSOF" ] || LSOF=/usr/sbin/lsof

# The pid listening on the port, or nothing.
listener() {
  "$LSOF" -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -n 1 || true
}

# 0 when "$1" is an Edge Trader server (python -m companion), not some other program.
is_edge_trader() {
  pgrep -f -- '-m companion( |$)' 2>/dev/null | grep -x "$1" >/dev/null
}

open_dashboard() {
  [ "$open_browser" = 1 ] || return 0
  open "$URL" >/dev/null 2>&1 || true
}

pid="$(listener)"
if [ -n "$pid" ]; then
  if is_edge_trader "$pid"; then
    echo "Edge Trader is already running (pid $pid) on $URL"
    open_dashboard
    exit 0
  fi
  echo "Port $PORT is already used by another program (pid $pid), not by Edge Trader." >&2
  echo "Stop that program, or choose another port with COMPANION_PORT." >&2
  exit 1
fi

if [ "$foreground" = 1 ]; then
  echo "Edge Trader on $URL. Ctrl+C stops it. Log: data/companion.log"
  exec "$PY" -m companion
fi

# Background server: it keeps running when this Terminal closes, and its output goes to a file.
mkdir -p data
OUT="data/companion.stdout.log"
echo "Starting Edge Trader (log: data/companion.log)"
nohup "$PY" -m companion >>"$OUT" 2>&1 </dev/null &
pid=$!
disown "$pid" 2>/dev/null || true

deadline=$((SECONDS + 30))
while [ "$SECONDS" -lt "$deadline" ]; do
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "Edge Trader stopped right after starting. The end of $OUT:" >&2
    tail -n 15 "$OUT" >&2
    exit 1
  fi
  [ -n "$(listener)" ] && break
  sleep 0.5
done
if [ -z "$(listener)" ]; then
  echo "Edge Trader (pid $pid) has not opened port $PORT after 30 s. Look at data/companion.log and $OUT." >&2
  exit 1
fi

echo "Edge Trader is running (pid $pid) on $URL. Stop it with scripts/macos/stop.sh."
echo "Entries stay disarmed until you arm them in the dashboard."
open_dashboard
