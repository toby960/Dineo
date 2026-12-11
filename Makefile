export PYTHONPATH := .:packages:apps/api:apps/worker
UV := uv run

.PHONY: db-up db-down install migrate api worker test test-module lint format typecheck check seed seed-live seed-edge web e2e

db-up:            ## start dev Postgres on :55432
	docker compose -f infra/docker/docker-compose.yml up -d db
db-down:
	docker compose -f infra/docker/docker-compose.yml down
install:
	uv sync
	cd apps/web && pnpm install
migrate:
	$(UV) python -m smartserve_api.migrate upgrade heads
api:
	$(UV) uvicorn smartserve_api.main:create_app --factory --reload --port 8000
worker:
	$(UV) python -m smartserve_worker.main
seed:            ## needs the API running; reads SMARTSERVE_BOOTSTRAP_TOKEN from .env
	set -a; [ -f .env ] && . ./.env; set +a; $(UV) python scripts/seed_demo.py
seed-live:       ## after `make seed` on a fresh database: puts every table into a mid-service state
	set -a; [ -f .env ] && . ./.env; set +a; $(UV) python scripts/seed_live_service.py
seed-edge:       ## edge-case data for docs/testing/UI_TEST_PLAN.md (2nd location, 2nd tenant, odd items/users)
	set -a; [ -f .env ] && . ./.env; set +a; $(UV) python scripts/seed_edge_cases.py
test:
	$(UV) pytest
test-module:      ## make test-module M=menu
	$(UV) pytest modules/$(M)
lint:
	$(UV) ruff check .
	$(UV) ruff format --check .
format:
	$(UV) ruff check . --fix
	$(UV) ruff format .
typecheck:
	$(UV) mypy packages modules apps/api apps/worker
check: lint typecheck test
web:
	cd apps/web && pnpm dev
e2e:
	cd apps/web && pnpm e2e
