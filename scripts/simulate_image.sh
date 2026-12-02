#!/usr/bin/env bash
# Rebuild what the Docker runtime stage contains, without Docker: only the files its COPY lines bring
# in (minus .dockerignore), only requirements.txt, a non-root user, a read-only /app. Then run the app,
# an import and a digest. This does NOT test the base image; it tests everything we put on top of it.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd); W=$(mktemp -d /tmp/imgsim.XXXXXX); APP=$W/app
mkdir -p "$APP/data" "$APP/outbox"
for f in pyproject.toml README.md alembic.ini; do cp "$f" "$APP/"; done
for d in cadence migrations config; do cp -r "$d" "$APP/$d"; done
find "$APP" -name __pycache__ -type d -prune -exec rm -rf {} +
python3 -m venv "$W/venv" && "$W/venv/bin/pip" install -q --no-cache-dir -r requirements.txt
id cadsim >/dev/null 2>&1 || useradd -u 10001 -M -s /usr/sbin/nologin cadsim
chown -R 10001:10001 "$APP/data" "$APP/outbox"; chmod -R a+rX,go-w "$APP"; chmod -R u+w "$APP/data" "$APP/outbox"
chmod a+rx "$W" "$W/venv"; chmod -R a+rX "$W/venv"
run() { setpriv --reuid 10001 --regid 10001 --clear-groups env -i PATH="$W/venv/bin:/usr/bin:/bin" PYTHONPATH="$APP" PYTHONDONTWRITEBYTECODE=1 \
  CADENCE_CONFIG_DIR="$APP/config" CADENCE_DATA_DIR="$APP/data" CADENCE_OUTBOX_DIR="$APP/outbox" CADENCE_DATABASE_URL="sqlite:///$APP/data/cadence.db" "$@"; }
cd "$APP"
echo "- production mode refuses to start with the dev login (expected):"
OUT=$(run CADENCE_ENV=production CADENCE_SECRET_KEY=$(head -c 24 /dev/urandom | base64) python -m uvicorn cadence.web.app:create_app --factory --port 8791 2>&1 || true)
echo "$OUT" | grep -q "Refusing to start" && echo "  refused, as designed" || echo "  NOT REFUSED"
echo "- config check, migrate, import, digest as uid 10001 on a read-only app folder:"
run CADENCE_ENV=dev python -m cadence.cli config check
run CADENCE_ENV=dev python -m cadence.cli db upgrade 2>&1 | tail -1
SRC=$(ls "$ROOT"/data/demo/*.json | head -1); cp "$SRC" "$APP/data/"
run CADENCE_ENV=dev python -m cadence.cli import "$APP/data/$(basename "$SRC")" | tail -1 | cut -c1-90
run CADENCE_ENV=dev python -m cadence.cli digest run | tail -1
echo "- app starts, serves, and survives a write attempt outside data/:"
run CADENCE_ENV=dev CADENCE_AUTH_MODE=dev CADENCE_SECRET_KEY=$(head -c 24 /dev/urandom | base64) python -m uvicorn cadence.web.app:create_app --factory --port 8792 >"$W/web.log" 2>&1 &
PID=$!; for i in $(seq 40); do curl -s -m1 localhost:8792/health >/dev/null && break; sleep 0.25; done
curl -s -m3 localhost:8792/health; echo
curl -s -m3 -o /dev/null -w "  /login %{http_code}, static css %{http_code}\n" localhost:8792/login; curl -s -m3 -o /dev/null -w "  css %{http_code}\n" "localhost:8792/static/app.css"
run touch "$APP/cadence/x" 2>&1 | sed 's|^|  write outside data is refused: |' || true
kill $PID 2>/dev/null; wait $PID 2>/dev/null || true
grep -ci "error\|traceback" "$W/web.log" | sed 's/^/  errors in server log: /'
rm -rf "$W"
