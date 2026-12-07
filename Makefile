SHELL := /bin/sh
export FARE_UID := $(shell id -u)
export FARE_GID := $(shell id -g)
PYTHON ?= python3
DC = docker compose
DEMO = $(DC) -f compose.yml -f compose.dev.yml --profile dev-mail

.PHONY: configure up demo live live-update down bootstrap seed migrate test backup restore-test

configure:
	@umask 077; mkdir -p .secrets; for name in postgres_password database_password; do \
		if [ ! -e ".secrets/$$name" ]; then openssl rand -hex 32 > ".secrets/$$name"; fi; \
	done

up: configure
	$(DC) up -d --build

demo: configure
	$(DEMO) up -d --build

live:
	$(PYTHON) infrastructure/live.py

live-update:
	$(PYTHON) infrastructure/live.py --update

down:
	$(DC) down

bootstrap:
	@test -n "$(EMAIL)" || { echo "Set EMAIL to the owner address"; exit 1; }
	$(DC) exec api python -m app.cli bootstrap "$(EMAIL)"

seed:
	$(DC) exec api python -m app.cli seed

migrate:
	$(DC) run --rm migrate

test:
	uv run --locked pytest
	cd frontend && npm ci && npm run test && npm run build

backup:
	@infrastructure/backup/backup.sh

restore-test:
	@infrastructure/backup/restore-test.sh
