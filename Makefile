.PHONY: setup lint types test glue39 airflow-check all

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

AIRFLOW_VENV = $(TZ_SCRATCH)/venv-ledgerpipe-aws-airflow
AIRFLOW_CONSTRAINTS = https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt

airflow-check:
	test -n "$(TZ_SCRATCH)"
	uv venv --clear --python 3.12 $(AIRFLOW_VENV)
	uv pip install --python $(AIRFLOW_VENV)/bin/python --group airflow pytest boto3 --constraint $(AIRFLOW_CONSTRAINTS)
	PYTHONPATH=src TZ_SCRATCH=$(TZ_SCRATCH) $(AIRFLOW_VENV)/bin/python -m pytest -o addopts="" -q tests/test_dag.py

all: lint types test glue39
