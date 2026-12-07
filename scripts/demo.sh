#!/usr/bin/env bash
# Reset a demo database and load two synthetic days. Day three is left to upload in the UI.
# Synthetic data only. Dates are relative to today so the data never looks stale.
set -euo pipefail
cd "$(dirname "$0")/.."
export CADENCE_DATABASE_URL="${CADENCE_DATABASE_URL:-sqlite:///data/demo.db}"
export CADENCE_IMPORT_MODE=recurring
if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
import pathlib, re, secrets
p = pathlib.Path(".env")
p.write_text(re.sub(r"CADENCE_SECRET_KEY=.*", "CADENCE_SECRET_KEY=" + secrets.token_urlsafe(32), p.read_text()))
PY
fi
rm -rf data/demo data/demo.db data/incoming
mkdir -p data/demo
read -r D1 D2 D3 A1 < <(python3 - <<'PY'
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

t = datetime.now(ZoneInfo("America/New_York")).date()  # the app's "today", not the machine's
y = t - timedelta(days=1)
names = [(y, "06"), (t, "06"), (t, "18")]
print(*(f"data/demo/engineering_editor-{x:%m-%d-%Y}_{h}_00_00.json" for x, h in names), y.isoformat())
PY
)
cadence fixtures make --rows 400 --seed 1 --as-of "$A1" --out "$D1"
cadence fixtures evolve --in "$D1" --out "$D2" --days 1 --seed 2
cadence fixtures evolve --in "$D2" --out "$D3" --days 0 --seed 3
cadence config check
cadence db upgrade
cadence import "$D1"
cadence import "$D2"
echo
echo "Demo ready. Upload $D3 on the Imports page (sign in as Admin One)."
echo "Start the app:  make run     then open http://127.0.0.1:8000"
