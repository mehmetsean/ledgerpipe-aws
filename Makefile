.PHONY: setup lint types test all

setup:
	uv venv --clear --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ".[dev]"

lint:
	. .venv/bin/activate && ruff check . && ruff format --check .

types:
	. .venv/bin/activate && mypy --strict src

test:
	. .venv/bin/activate && pytest

all: lint types test
