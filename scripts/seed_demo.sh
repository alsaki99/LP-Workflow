#!/usr/bin/env bash
# Build and load the realistic invented backlog (cadence/seed.py, seed/config).
# Synthetic data only. Dates are relative to today (America/New_York) so it never looks stale.
#
#   bash scripts/seed_demo.sh                      # a fresh SQLite database at data/seed.db
#   CADENCE_DATABASE_URL=postgresql+psycopg://... bash scripts/seed_demo.sh   # a hosted Postgres
#
# SEED_PROJECTS (default 600) sets the size, SEED_DAYS (default 30) the business days of history.
# With an already-set CADENCE_DATABASE_URL the script loads into that database and does NOT delete
# anything first: point it at an empty database.
set -euo pipefail
cd "$(dirname "$0")/.."
export CADENCE_CONFIG_DIR="seed/config"
export CADENCE_IMPORT_MODE=recurring
if [ -z "${CADENCE_DATABASE_URL:-}" ]; then
  export CADENCE_DATABASE_URL="sqlite:///data/seed.db"
  rm -f data/seed.db
fi
if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
import pathlib, re, secrets
p = pathlib.Path(".env")
p.write_text(re.sub(r"CADENCE_SECRET_KEY=.*", "CADENCE_SECRET_KEY=" + secrets.token_urlsafe(32), p.read_text()))
PY
fi
rm -rf data/seed
mkdir -p data/seed
AS_OF="$(python3 - <<'PY'
from datetime import datetime
from zoneinfo import ZoneInfo

print(datetime.now(ZoneInfo("America/New_York")).date().isoformat())  # the app's "today"
PY
)"
cadence seed make --as-of "$AS_OF" --out data/seed --projects "${SEED_PROJECTS:-600}" --days "${SEED_DAYS:-30}" --seed 7
cadence config check
cadence db upgrade
# oldest first: the names are MM-DD-YYYY, so sort on year, then month, then day
for f in $(ls data/seed/engineering_editor-*.json | sort -t- -k4,4 -k2,2 -k3,3); do
  cadence import "$f"
done
cadence seed records
echo
echo "Seed data ready (readable list: data/seed/projects.csv). Sign in as dana.whitfield@example.com (director)."
echo "Start the app:"
case "$CADENCE_DATABASE_URL" in
  sqlite*) SHOWN_URL="$CADENCE_DATABASE_URL" ;;
  *) SHOWN_URL="<your database URL>" ;;  # never print a hosted database's password
esac
echo "  CADENCE_DATABASE_URL=${SHOWN_URL} CADENCE_CONFIG_DIR=seed/config CADENCE_IMPORT_MODE=recurring make run"
echo "then open http://127.0.0.1:8000"
