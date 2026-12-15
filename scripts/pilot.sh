#!/usr/bin/env bash
# The persistent local LP Flow pilot: invented data, one opening import, then everything is recorded
# in the app and kept across restarts. Synthetic data only.
#
#   bash scripts/pilot.sh make [TARGET]    build a NEW database (default data/pilot.db); refuses an existing one
#   bash scripts/pilot.sh run [TARGET]     start the app on it; run it again to restart: nothing is re-imported
#   bash scripts/pilot.sh fresh TARGET     a new trial: TARGET is required and must not exist yet
#
# This is NOT the recurring replay (`make seed-demo`) and NOT the hosted 21-job demo.
set -euo pipefail
cd "$(dirname "$0")/.."
cmd="${1:-}"
target="${2:-data/pilot.db}"
if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
import pathlib, re, secrets
p = pathlib.Path(".env")
p.write_text(re.sub(r"CADENCE_SECRET_KEY=.*", "CADENCE_SECRET_KEY=" + secrets.token_urlsafe(32), p.read_text()))
PY
fi
export CADENCE_CONFIG_DIR=pilot/config
export CADENCE_IMPORT_MODE=initial
export CADENCE_DATABASE_URL="sqlite:///${target}"
case "$cmd" in
  make)
    cadence config check
    cadence pilot make --target "$target" --config pilot/config
    ;;
  fresh)
    if [ -z "${2:-}" ]; then
      echo "A fresh trial needs an explicit new target, for example: bash scripts/pilot.sh fresh data/pilot-2.db" >&2
      exit 2
    fi
    cadence config check
    cadence pilot make --target "$target" --config pilot/config
    ;;
  run)
    if [ ! -f "$target" ]; then
      echo "No pilot database at $target. Build one first: bash scripts/pilot.sh make" >&2
      exit 1
    fi
    cadence db upgrade   # only applies a newer schema; keeps every saved row
    exec uvicorn cadence.web.app:create_app --factory --host 127.0.0.1 --port 8000
    ;;
  *)
    echo "usage: scripts/pilot.sh make [TARGET] | run [TARGET] | fresh TARGET" >&2
    exit 2
    ;;
esac
