# ledgerpipe-aws

Status: early build. Built so far: the table schema copied from synthbiz, the landing CSV reader, the batch manifest parser, a seeded helper that plants quality errors into a batch, the quality checks, a decoder for the S3 SHA-256 checksum, the transform to Parquet and seven gold view files run in DuckDB, the cost estimate with its dated price file `prices.toml` (see [docs/cost.md](docs/cost.md)), the five Lambda handlers (`on_landing`, `quality_gate`, `run_report`, `copy_to_bronze`, `swap_silver`) and the Glue job script `src/ledgerpipe/glue_job.py`, tested with moto for S3 and Step Functions and with a small Glue fake that checks every call against the botocore model, never run on real AWS or in Glue, with unit and property tests, and a test that reads real synthbiz output, the state machine file `infra/statemachine/ledgerpipe-run.asl.json.tftpl` with the checker and walker `asl.py`, the Airflow DAG file `dags/ledgerpipe_run.py` (see [docs/orchestration.md](docs/orchestration.md)), and the Terraform under `infra/` for the buckets, the key, the Glue catalog, the Athena workgroup, the five Lambda functions, the Glue job, the EventBridge rule, the state machine and the IAM roles, with `terraform test` (see [docs/iam.md](docs/iam.md)), the tflint, checkov and pin checks, a guard script for the terraform runs (`scripts/tf_guard.py`), a benchmark of the quality checks and of bytes scanned with `scripts/reproduce_readme.py` (see [docs/benchmark.md](docs/benchmark.md)), and a local demo that runs one batch with no AWS account and writes a static run report (`make demo`, see Quickstart). The state machine file and the DAG file have never run anywhere. The Terraform has never been applied to an account. The planned design is in [docs/spec.md](docs/spec.md) and [docs/design.md](docs/design.md).

ledgerpipe-aws is planned to be a small, checkable AWS pipeline for synthetic ledger data: S3, Glue, Athena, Lambda, EventBridge and Step Functions, described in Terraform, with plain Python for the logic. Every claim is planned to have a check that runs on this machine with no AWS account.

This code has never run on a real AWS account. Nothing here has been deployed.

Not affiliated with Amazon Web Services.

## Quickstart

1. Install: `make setup`
2. Run one batch: `make demo`
3. Open `demo/out/report.html` in a browser.
4. Run a batch with planted errors: `make demo-rejected`
5. Open `demo/out/report-rejected.html`.

Both commands run on this machine with no AWS account. synthbiz writes a small synthetic batch, moto holds the S3 buckets, and the same Python functions the Lambda functions and the Glue job call run in the order that a walk of the state machine file gives. DuckDB runs the gold view files. Step Functions, Lambda, Glue and Athena do not run.

The report is one HTML file with no script and no outside address. It shows the result, every quality check with its failed row count, the walked states with local timings, row counts per table, the first rows of each gold view, and a cost estimate from `prices.toml`. The usage behind the estimate is local (timings, file sizes and calls to moto S3), not measured on AWS. The second report shows the planted errors, the rejected path and the check counts. `make demo` fails when the run does not succeed, and `make demo-rejected` fails when the batch is not rejected. Details and limits are in the Demo section of [docs/spec.md](docs/spec.md).

## Check what exists today

1. Install: `make setup`
2. Run the checks: `make all`

The checks today run ruff, mypy in strict mode, pytest, `make glue39` and the Terraform checks `make tf-fmt`, `make tf-validate`, `make tf-test`, `make tf-catalog-check`, `make tflint`, `make checkov`, `make pins`, `make bench-quick`, `make reproduce`, `make demo` and `make demo-rejected` (`make bench-quick` runs the streaming quality checks and the pandas baseline on synthbiz seed 42 data, plain and with planted errors, and fails if the results differ; `make reproduce` fails when a number in the Benchmark section below or a bytes table in docs/benchmark.md differs from a recomputed value; `make bench` records the full run in docs/benchmark.md; `make tf-catalog-check` fails when `infra/modules/catalog/tables.json` differs from what `scripts/gen_catalog_tables.py` writes; the others need the terraform command, version 1.7 or newer; `make tflint` and `make checkov` need those two tools installed at the versions in `tools.pins`, which `make pins` checks; docs/checks.md lists the 15 checkov checks that are skipped and why). They cover the schema, the landing reader, the manifest parser, the planting helper, the quality checks, the checksum decoder and the handlers (with moto, no AWS account), the transform from CSV rows to Parquet, the gold view SQL run in DuckDB, the cost estimate, the state machine file (checked and walked offline), the local demo and its report page, and the license fields. The property tests use hypothesis. The gold view tests compare DuckDB results with a pure Python sum over the landing CSV and with hand-derived values. `make glue39` runs the shared module tests under Python 3.9 and not the handler tests, because the handlers target the Lambda runtime (Python 3.12), not the Python 3.9 of the Glue Python shell job type. The target downloads Python 3.9 with uv. The workflow in `.github/workflows/ci.yml` runs ruff, ruff format, mypy strict, pytest, `make glue39`, `make bench-quick`, `make reproduce`, `make demo`, `make demo-rejected`, the Terraform targets and the tflint, checkov and pin checks, after a step that prints the terraform version and stops below 1.7. The same workflow runs on every push to main and every pull request. The checks also run locally with `make all`. `make airflow-check` is a separate check, not part of `make all` and not run in the CI workflow: it installs a pinned Apache Airflow into its own virtual environment (the Makefile variable `AIRFLOW_VENV`), needs network access, and runs the DAG test of `dags/ledgerpipe_run.py`. Plain `pytest` skips that test when Airflow is absent. The full check list in docs/spec.md is planned. The dev install pulls synthbiz from GitHub, so it needs network access.

`make tf-init`, `make tf-validate` and `make tf-test` start terraform through `scripts/tf_guard.py`, which stops terraform and its provider processes after a killed run (up to 5 seconds later, SIGKILL). `make tf-fmt` calls terraform directly. `make tf-guard-check` kills the guard during a real `terraform test` and checks that no process of the group is left. POSIX only. The full description and the known limits are in [docs/spec.md](docs/spec.md).

## Benchmark

The numbers are for the gold view `fct_trial_balance_monthly` on synthbiz seed 42, medium size, 12 months. Bytes come from Parquet metadata (compressed column chunks) and may differ from what Athena reports. The headline ratio mixes three effects: Parquet compression, column pruning and partition pruning. One period is the last month in the data (the latest period folder of `journal_lines`). Athena bills at least 10 MiB per query (see [docs/cost.md](docs/cost.md)), so at these sizes the real bill would be that minimum: the ratio is a scan volume ratio, not a cost ratio. Parquet bytes leave out file footers, so they are a lower bound. Parquet columns means only the columns the view uses. One period also reads one month of the partitioned `journal_lines` table. `make reproduce` recomputes every number in this table and the bytes tables in docs/benchmark.md, and fails if one differs. It does not reproduce the timing table, which is one recorded run on one machine. Time and memory against a pandas baseline are in [docs/benchmark.md](docs/benchmark.md); tracemalloc may not see every buffer of the pandas C parser, so the pandas peak could be understated. That baseline compares time and memory only and is not the AWS cost driver.

| Number | Value |
| --- | --- |
| CSV bytes read by fct_trial_balance_monthly | 450716 |
| Parquet bytes, referenced columns, all periods | 31556 |
| Parquet bytes, referenced columns, one period | 3536 |
| CSV bytes divided by Parquet bytes, all periods | 14.3x |
| CSV bytes divided by Parquet bytes, one period (headline) | 127.5x |

## Usage notes

One test reads a list of banned words from the file named in the environment variable `LEDGERPIPE_BANNED_WORDS` and skips when it is not set. `make test` passes the path given as `DENYLIST=<path>` in `LEDGERPIPE_BANNED_WORDS` and skips the test when no path is given. The CI workflow does not have that file, so CI skips the test, and the test output names the skip reason.

`make glue39` needs uv and a network download of Python 3.9 the first time.

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Limits

- No deploy to a real account is planned.
- The local demo never ran on real AWS. It calls the handler functions and the Glue job script in one Python process, with moto for S3, an in-memory stand-in for the Glue catalog and DuckDB for the gold views. It does not run Step Functions, so the payload wiring of the state machine file is not exercised.
- In the run report, the per-check results and the cost estimate are filled only by the local demo. The state machine file passes neither to `run_report`.
- Cost figures are an estimate from a dated price file and local usage, not a bill. Some prices in `prices.toml` are marked "not confirmed: check source".
- The Lambda functions have no dead letter queue and no reserved concurrency. The state machine and EventBridge retries are the failure path.
- The state machine has no execution logging and no X-Ray tracing.
- All data is synthetic. See [DATA.md](DATA.md).
- The balance sheet view sums accounts by account type and assumes every account of a type has the same normal side, so a contra account would get the wrong sign.
- The gold views are tested in DuckDB, not in Athena. A parse check with sqlglot in the Trino dialect covers syntax only.

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
