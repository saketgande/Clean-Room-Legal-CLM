# AEGIS Legal CLM — switch between Docker and native (no-Docker) runs.
#
#   make up            -> run everything in Docker
#   make local         -> run everything as host processes (no Docker)
#
# Run `make help` for the full list.

COMPOSE      ?= docker compose
# docker-compose.yml is the dev stack; production has its own file (built images, no mounts).
COMPOSE_PROD ?= docker compose -f deploy/docker-compose.prod.yml --project-directory .

.PHONY: help dev dev-build up up-build prod prod-build down stop restart logs ps \
        migrate seed shell test test-db test-db-reset rebuild nuke local local-backend local-frontend

help:
	@echo "WITH Docker — DEVELOPMENT (hot reload, source bind-mounted; default):"
	@echo "  make dev          start in dev mode (= make up)"
	@echo "  make dev-build    rebuild dev images, then start"
	@echo ""
	@echo "WITH Docker — PRODUCTION (built images, no bind mounts):"
	@echo "  make prod         start in production mode"
	@echo "  make prod-build   rebuild prod images, then start"
	@echo ""
	@echo "Shared:"
	@echo "  make down         stop & remove containers (keeps data volumes)"
	@echo "  make stop         stop containers (keep them)"
	@echo "  make restart      restart all services"
	@echo "  make logs         tail logs for all services"
	@echo "  make ps           show service status"
	@echo "  make migrate      run Alembic migrations (alembic upgrade head)"
	@echo "  make seed         seed the default admin user"
	@echo "  make test-db      create the separate test database (legal_clm_test), migrate + seed it"
	@echo "  make test-db-reset  drop and recreate the test database"
	@echo "  make test         run the backend test suite against the test database"
	@echo "  make shell        open a shell in the backend container"
	@echo "  make nuke         stop & DELETE data volumes (full reset)"
	@echo ""
	@echo "WITHOUT Docker (needs local Postgres+Redis running):"
	@echo "  make local            api + worker + beat + frontend"
	@echo "  make local-backend    backend only"
	@echo "  make local-frontend   frontend only"

# ---- Docker -------------------------------------------------------------
backend/.env:
	@cp backend/.env.example backend/.env
	@echo "[make] created backend/.env from backend/.env.example — add your API keys + secrets there."

# --- Development (default): docker-compose.yml ---------------------------
dev: up
dev-build: up-build

up: backend/.env
	$(COMPOSE) up -d

up-build: backend/.env
	$(COMPOSE) up -d --build

# --- Production: deploy/docker-compose.prod.yml ---------------------------
prod: backend/.env
	$(COMPOSE_PROD) up -d

prod-build: backend/.env
	$(COMPOSE_PROD) up -d --build

down:
	$(COMPOSE) down

stop:
	$(COMPOSE) stop

restart:
	$(COMPOSE) restart

logs:
	$(COMPOSE) logs -f

ps:
	$(COMPOSE) ps

migrate: backend/.env
	$(COMPOSE) run --rm migrate

seed:
	$(COMPOSE) exec backend python -m app.devtools seed

shell:
	$(COMPOSE) exec backend bash

# ---- Tests: always a separate database, never the dev one (see backend/tests/_testdb.py) ----
TEST_DB     ?= legal_clm_test
TEST_DB_URL ?= postgresql+psycopg://legal_clm:legal_clm@postgres:5432/$(TEST_DB)
# The tests log in as admin@example.com / local-dev-password (see test_word_editor.py); the dev container's
# backend/.env overrides the seed admin, so the test database always seeds these values explicitly.
TEST_ADMIN_EMAIL    ?= admin@example.com
TEST_ADMIN_PASSWORD ?= local-dev-password

# Idempotent: creates the database when missing, then brings it to the current migration head and
# seeds the dev admin (several tests log in as admin@example.com). Re-run after adding a migration.
test-db:
	@$(COMPOSE) exec -T postgres psql -U legal_clm -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$(TEST_DB)'" | grep -q 1 \
	  || $(COMPOSE) exec -T postgres psql -U legal_clm -d postgres -c "CREATE DATABASE $(TEST_DB)"
	$(COMPOSE) exec -T -e DATABASE_URL=$(TEST_DB_URL) backend alembic upgrade head
	$(COMPOSE) exec -T -e DATABASE_URL=$(TEST_DB_URL) -e ENVIRONMENT=test \
	  -e DEV_SEED_ADMIN_EMAIL=$(TEST_ADMIN_EMAIL) -e DEV_SEED_ADMIN_PASSWORD=$(TEST_ADMIN_PASSWORD) backend python -m app.devtools seed

# Drops the test database (it accumulates rows across runs) and rebuilds it.
test-db-reset:
	$(COMPOSE) exec -T postgres psql -U legal_clm -d postgres -c "DROP DATABASE IF EXISTS $(TEST_DB) WITH (FORCE)"
	$(MAKE) test-db

test:
	$(COMPOSE) exec backend python -m pytest -q

rebuild: backend/.env
	$(COMPOSE) build --no-cache

# Full reset: removes containers AND the postgres/redis/contract volumes.
nuke:
	$(COMPOSE) down -v

# ---- Native (no Docker) -------------------------------------------------
local:
	ENVIRONMENT=development ./start.sh

local-backend:
	ENVIRONMENT=development ./start.sh backend

local-frontend:
	ENVIRONMENT=development ./start.sh frontend
