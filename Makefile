SHELL := /bin/zsh

VENV := .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
UVICORN := $(VENV)/bin/uvicorn
PYTEST := $(VENV)/bin/pytest
APP_URL ?= http://127.0.0.1:8000

.PHONY: venv install test test-unit test-integration run db-init db-up db-down stack-up stack-down stack-smoke smoke e2e-local recover recover-api recover-watch health segment-metrics frontend-install frontend-dev frontend-build

venv:
	python3 -m venv $(VENV)

install:
	$(PIP) install -e '.[dev]'

test:
	$(PYTEST) -m "not integration"

test-unit:
	$(PYTEST) -m "not integration"

test-integration:
	$(PYTEST) -m integration

run:
	$(UVICORN) app.main:app --reload

db-init:
	psql "$$DATABASE_URL" -f sql/001_init.sql

db-up:
	docker compose up -d postgres

db-down:
	docker compose down

stack-up:
	docker compose up -d postgres api recover_worker

stack-down:
	docker compose down

stack-smoke:
	./scripts/smoke_stack.sh

smoke:
	$(PY) scripts/smoke_e2e.py

e2e-local:
	./scripts/e2e_local.sh

recover:
	$(PY) scripts/recover_sessions.py

recover-api:
	curl -sS -X POST "$(APP_URL)/admin/recover" \
		-H "Content-Type: application/json" \
		-H "x-admin-token: $$ADMIN_TOKEN" \
		-d '{"older_than_seconds":120}'

recover-watch:
	$(PY) scripts/recover_worker.py --interval-seconds 30 --older-than-seconds 120

health:
	curl -sS -H "x-admin-token: $$ADMIN_TOKEN" "$(APP_URL)/admin/health"

segment-metrics:
	$(PY) scripts/segment_metrics.py --since-hours 168

frontend-install:
	cd frontend-vue && npm install

frontend-dev:
	cd frontend-vue && npm run dev

frontend-build:
	cd frontend-vue && npm run build
