# Changelog

## 0.1.0 (unreleased)

First version, not released. Every step of the build plan in `docs/spec.md` is built; nothing has run on a real AWS account.

- Docs: README rewritten (lead, status list, check list, limits), an architecture diagram in `docs/design.md`, ADR 4 (terraform guard) and ADR 5 (local demo), and the spec status lines brought in line with the code.
- CI: the terraform job also runs `make tf-guard-check`, `make all` runs it too, and `tests/test_ci_targets.py` checks that the two jobs cover every target of `make all`.
- Fixes: `scripts/tf_guard.py` handles a broken pipe to its start gate and installs its signal handlers before it starts terraform; `scripts/tf_guard_check.py` builds its paths from the script location and stops the guard and any left over group when it fails; `write_report` removes its temp file when the write fails; the run report has a phone breakpoint.
- Local demo: `make demo` runs one synthbiz batch with moto S3, the handler functions, the Glue job script and DuckDB in the order the state machine walk gives, and writes a static HTML run report under `demo/out/`; `make demo-rejected` does the same for a batch with planted errors and shows the rejected path. Both run in `make all` and CI. `run_report` writes the per-check results and a cost estimate when its event has `checks` and `usage`, and `cost.as_dict` is new. mypy and the coverage limit now cover `demo/`.
- `scripts/tf_guard.py`: `make tf-init`, `make tf-validate` and `make tf-test` start terraform through a guard that stops the terraform process group when the guard is gone, so a killed run leaves no process of that group behind. The guard has no timeout of its own. Tested with a stand-in script; `make tf-guard-check` runs it against real terraform.
- Benchmark: streaming quality checks against a pandas baseline (equal results asserted first, on plain and planted data), bytes scanned per gold view from Parquet metadata, `docs/benchmark.md`, and `scripts/reproduce_readme.py --check` for the README numbers, with `make bench-quick`, `make bench` and `make reproduce`. pandas is a new dev dependency.
- Terraform for five Lambda functions, the Glue job, the EventBridge rule on the manifest object, the state machine and seven least privilege IAM roles, with `terraform test`; the archive provider is added. `glue_job.py` also reads `--LAKE_BUCKET`, because the Terraform sets no environment variable on the job. Never applied to an account.
- Terraform for four buckets, one rotating key, the Glue catalog (ten bronze and ten silver tables from `ledgerpipe.schema`) and the `ledgerpipe` Athena workgroup, with `terraform test` using mock providers, a schema drift test, the targets `tf-fmt`, `tf-validate`, `tf-test` and `tf-catalog-check`, a CI job and `docs/iam.md`. Never applied to an account.
- State machine file, ASL loader, checker and walker (`asl.py`), step helpers (`steps.py`), the Airflow DAG file and `docs/orchestration.md`. The loader fills placeholders in one pass, escapes text values as JSON, reads the file without following links and limits it to 1 MiB. The walker enters Map item processors and follows the first matching Catch rule. The DAG test runs with `make airflow-check`.

- Lambda handlers `on_landing`, `quality_gate` and `run_report` with a client factory, tested with moto S3 and Step Functions (never run on real AWS). moto is now pinned with the `stepfunctions` extra.
- Cost checks: negative zero, whitespace in the source address and a non-date `today` argument give a `CostError`.
- Cost estimate (`ledgerpipe.cost`) and the dated price file `prices.toml`, with a loader that reports bad files as `CostError`, and `docs/cost.md`.
- Spec: aging bucket names, superseded tagging scope, CI text. Pinned the whole `glue39` group.
- Python 3.9 check for the shared modules (`make glue39`), spec fixes for rollback, quarantine, gold views and checksums.
- Transform from CSV rows to Parquet (`cast_row`, `write_parquet`) and the seven gold view files in `sql/gold`, with DuckDB and sqlglot tests. `cast_row` rejects empty money and date cells, and `write_parquet` rejects a non-empty output folder and partition values that differ only by case. pyarrow, duckdb and sqlglot are pinned dev dependencies.
- Seeded helper that plants quality errors into a batch, and an S3 SHA-256 checksum decoder.
- Landing CSV reader and batch manifest parser, with unit, property and real-output tests.
- Scaffold: pinned dev tools, license fields, schema copied from synthbiz, local check.
