.PHONY: install test lint shell docker

VENV ?= .venv
PY := $(VENV)/bin/python

install:
	python3 -m venv $(VENV)
	$(PY) -m pip install -q -e '.[dev]'

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check forgemcu tests

shell:
	$(VENV)/bin/forgemcu

docker:
	docker build -t forgemcu .
