#!/usr/bin/env bash
# ffl-counter-pos. TEST data and TEST cards only. Python 3.9+ standard library, no installs.
# Not legal or compliance advice: the dealer is responsible for 4473, NICS and state rules.
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-serve}" in
  test)   exec python3 -m unittest discover -s tests -t . -v ;;
  uitest) exec bash tools/uitest.sh ;;
  demo)   # fresh throwaway data folder, PIN shown once on this terminal only
          export POS_DATA="${POS_DATA:-$(mktemp -d)}"; export POS_PIN_FILE="$POS_DATA/owner.pin"
          python3 -c "from counter_pos import auth; auth.ensure_pin_file('$POS_PIN_FILE')"
          echo "Demo data folder: $POS_DATA"
          echo "Demo PIN (this run only): $(cat "$POS_PIN_FILE")"
          echo "Open http://127.0.0.1:${POS_PORT:-8795}/?demo=1"
          exec python3 -m counter_pos.server ;;
  check-config) exec python3 -c "from counter_pos import config as c; s=c.SETTINGS; print('OK', c.config_path()); print(s['shop']['name'], '|', s['state_rules']['state'], 'rules |', 'tax', s['tax']['rate_bp']/100, '%', s['tax']['label']); print(c.DISCLAIMER)" ;;
  reset)  rm -f data/pos.sqlite3 && rm -rf data/outbox && echo "Test DB reset (reseeds fake data on next start). PIN file kept." ;;
  serve)  exec python3 -m counter_pos.server ;;
  *)      echo "usage: ./run.sh [serve|demo|test|uitest|check-config|reset]"; exit 2 ;;
esac
