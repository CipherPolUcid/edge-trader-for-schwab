#!/usr/bin/env bash
# Edge Trader for Schwab: stop the server that runs from THIS folder. Mirror of stop.bat.
# Orders already at Schwab are not affected.
#
#   scripts/macos/stop.sh
#
# A server is "this folder's" when its command line is `... -m companion` and its working directory is
# this folder, so a demo copy or a second install elsewhere keeps running. It gets SIGTERM, the same
# clean shutdown as Ctrl+C, and a request that is still running is allowed to finish. If it has not
# exited after 10 s the script says so and leaves the choice of `kill -9` to you.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
LSOF="$(command -v lsof || true)"
[ -n "$LSOF" ] || LSOF=/usr/sbin/lsof

mine=""
elsewhere=0
for pid in $(pgrep -f -- '-m companion( |$)' 2>/dev/null || true); do
  cwd="$("$LSOF" -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1 || true)"
  if [ "$cwd" = "$ROOT" ]; then
    mine="$mine $pid"
  elif [ -n "$cwd" ]; then
    elsewhere=$((elsewhere + 1))
  fi
done

if [ -z "$mine" ]; then
  echo "Edge Trader is not running from $ROOT."
  if [ "$elsewhere" -gt 0 ]; then
    echo "($elsewhere Edge Trader process(es) run from other folders; left alone.)"
  fi
  exit 0
fi

stuck=0
for pid in $mine; do
  kill -TERM "$pid" 2>/dev/null || true
  deadline=$((SECONDS + 10))
  while kill -0 "$pid" 2>/dev/null && [ "$SECONDS" -lt "$deadline" ]; do
    sleep 0.5
  done
  if kill -0 "$pid" 2>/dev/null; then
    echo "Edge Trader (pid $pid) is still running 10 s after SIGTERM. An order action may be in flight:" >&2
    echo "check the dashboard first; if you are sure, run  kill -9 $pid" >&2
    stuck=1
  else
    echo "Stopped Edge Trader pid $pid"
  fi
done
exit "$stuck"
