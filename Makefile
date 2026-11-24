.PHONY: setup lint types test glue39 all

GLUE39_TESTS = tests/test_landing.py tests/test_manifest.py tests/test_planting.py tests/test_checksum.py

setup:
	uv venv --clear --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ".[dev]"

lint:
	. .venv/bin/activate && ruff check . && ruff format --check .

types:
	. .venv/bin/activate && mypy --strict src

test:
	. .venv/bin/activate && pytest

glue39:
	uv venv --clear --python 3.9 .venv39
	uv pip install --python .venv39/bin/python --group glue39
	PYTHONPATH=src .venv39/bin/python -m pytest -o addopts="" -q $(GLUE39_TESTS)

all: lint types test glue39
