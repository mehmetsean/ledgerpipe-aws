.PHONY: setup lint types test glue39 airflow-check tf-init tf-fmt tf-validate tf-test tf-guard-check tf-catalog-check tflint checkov pins bench bench-quick reproduce demo demo-rejected all

GLUE39_TESTS = tests/test_landing.py tests/test_manifest.py tests/test_planting.py tests/test_checksum.py
GLUE39_SOURCES = src/ledgerpipe/glue_job.py src/ledgerpipe/transform.py src/ledgerpipe/handlers/clients.py src/ledgerpipe/handlers/common.py

setup:
	uv venv --clear --python 3.12 .venv
	uv pip install --python .venv/bin/python -e ".[dev]"

lint:
	. .venv/bin/activate && ruff check . && ruff format --check .

types:
	. .venv/bin/activate && mypy --strict src demo

DENYLIST ?=
BANNED_ENV = $(if $(wildcard $(DENYLIST)),LEDGERPIPE_BANNED_WORDS=$(DENYLIST))

test:
	. .venv/bin/activate && $(BANNED_ENV) pytest -rs

glue39:
	uv venv --clear --python 3.9 .venv39
	uv pip install --python .venv39/bin/python --group glue39
	PYTHONPATH=src .venv39/bin/python -m pytest -o addopts="" -q $(GLUE39_TESTS)
	.venv39/bin/python -m py_compile $(GLUE39_SOURCES)

AIRFLOW_VENV ?= .venv-airflow
AIRFLOW_CONSTRAINTS = https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt

airflow-check:
	uv venv --clear --python 3.12 $(AIRFLOW_VENV)
	uv pip install --python $(AIRFLOW_VENV)/bin/python --group airflow --constraint $(AIRFLOW_CONSTRAINTS)
	PYTHONPATH=src $(AIRFLOW_VENV)/bin/python -m pytest -o addopts="" -q tests/test_dag.py

TF = python3 scripts/tf_guard.py -chdir=infra

tf-init:
	$(TF) init -backend=false -input=false

tf-fmt:
	terraform -chdir=infra fmt -check -recursive

tf-validate: tf-init
	$(TF) validate

tf-test: tf-init
	$(TF) test

tf-guard-check: tf-init
	python3 scripts/tf_guard_check.py

tf-catalog-check:
	PYTHONPATH=src python3 scripts/gen_catalog_tables.py --check

TFLINT_CONFIG = $(CURDIR)/.tflint.hcl

tflint:
	tflint --init --config $(TFLINT_CONFIG)
	tflint --chdir infra --recursive --config $(TFLINT_CONFIG)
	! tflint --chdir tests/tflint_fixture --config $(TFLINT_CONFIG) --only aws_instance_invalid_type

checkov:
	checkov --config-file .checkov.yaml

pins:
	python3 scripts/check_pins.py

bench-quick:
	. .venv/bin/activate && python benchmarks/run.py --quick

bench:
	. .venv/bin/activate && python benchmarks/run.py --write docs/benchmark.md

reproduce:
	. .venv/bin/activate && python scripts/reproduce_readme.py --check

demo:
	. .venv/bin/activate && python demo/run_local.py --out demo/out/report.html

demo-rejected:
	. .venv/bin/activate && python demo/run_local.py --rejected --out demo/out/report-rejected.html

all: lint types test glue39 tf-fmt tf-validate tf-test tf-guard-check tf-catalog-check tflint checkov pins bench-quick reproduce demo demo-rejected
