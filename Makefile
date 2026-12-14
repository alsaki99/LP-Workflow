.PHONY: install check test fmt run db fixtures demo seed-demo clean ui-audit brute-force journeys test-postgres scale image-sim

install:
	pip install -r requirements-dev.txt
	pip install -e . --no-deps

check:
	ruff check cadence tests migrations
	ruff format --check cadence tests migrations
	pytest

test:
	pytest

fmt:
	ruff format cadence tests migrations
	ruff check --fix cadence tests migrations

run: 
	uvicorn cadence.web.app:create_app --factory --reload --host 127.0.0.1 --port 8000

db:
	cadence db upgrade

fixtures:
	cadence fixtures make --rows 400 --seed 1 --as-of 2026-11-23 --out data/demo/engineering_editor-11-23-2026_09_00_00.json
	cadence fixtures evolve --in data/demo/engineering_editor-11-23-2026_09_00_00.json --out data/demo/engineering_editor-11-24-2026_09_00_00.json --days 1 --seed 2

demo:
	bash scripts/demo.sh

seed-demo:  ## realistic invented backlog with 30 days of history, in data/seed.db
	bash scripts/seed_demo.sh

test-postgres:  ## needs CADENCE_TEST_POSTGRES_URL, for example postgresql+psycopg://user:pw@localhost/postgres
	pip install -r requirements-postgres.txt
	pytest

scale:
	python3 scripts/scale_check.py --rows 20000

image-sim:
	bash scripts/simulate_image.sh

brute-force:
	python3 scripts/brute_force.py --base-url $${CADENCE_BASE_URL:-http://127.0.0.1:8000}

journeys:
	python3 scripts/user_journeys.py --base-url $${CADENCE_BASE_URL:-http://127.0.0.1:8000}

ui-audit:
	python3 scripts/ui_audit.py --base-url $${CADENCE_BASE_URL:-http://127.0.0.1:8000}

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache build *.egg-info
