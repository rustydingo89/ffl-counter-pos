#!/usr/bin/env bash
# Headless iPad-size browser tests against a throwaway server and data folder.
# Needs Node 18+ and Chrome (CHROME_PATH, default /usr/bin/google-chrome); run `npm ci` in uitest/ first.
# Writes screenshots to docs/screenshots/ (set SHOTS=/some/dir/ to put them elsewhere).
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${UI_PORT:-8799}"
BASE="http://127.0.0.1:$PORT"
TMP="$(mktemp -d)"
export POS_DATA="$TMP/data" POS_PIN_FILE="$TMP/data/owner.pin" POS_PORT="$PORT"
export SHOTS="${SHOTS:-$PWD/docs/screenshots/}"
mkdir -p "$SHOTS"
start() { python3 -m counter_pos.server >"$TMP/server.log" 2>&1 & PID=$!
  for _ in $(seq 50); do curl -fs "$BASE/api/session" >/dev/null 2>&1 && return; sleep 0.1; done
  cat "$TMP/server.log"; exit 1; }
stop() { kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true; }
trap 'stop; rm -rf "$TMP"' EXIT
start
node uitest/smoke.js "$BASE"
node uitest/mainshot.js "$BASE"
stop
rm -f "$POS_DATA/pos.sqlite3"
python3 tools/seed_expiring_demo.py "$POS_DATA/pos.sqlite3"
start
node uitest/expiring.js "$BASE"
echo "All UI tests passed"
