.PHONY: install test lint backend frontend build-frontend docker

VENV ?= .venv
PY := $(VENV)/bin/python

install:
	python3 -m venv $(VENV)
	$(PY) -m pip install -q -e '.[dev]'
	cd frontend && npm ci

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check forgemcu tests

backend:
	$(PY) -m forgemcu serve --reload

frontend:
	cd frontend && npm run dev

build-frontend:
	cd frontend && npm run build

docker:
	docker build -t forgemcu .
