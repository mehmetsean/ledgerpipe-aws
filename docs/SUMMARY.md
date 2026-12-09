# ledgerpipe-aws in two minutes

## What it solves

A ledger batch that lands in a data lake can break accounting rules (an entry that does not
balance, a key with no parent, a bad period), and a query over raw CSV reads every byte of every
column. This repo is a small AWS pipeline that checks a batch before it is loaded, writes Parquet
and seven gold views, and prints a cost estimate per run. It uses synthetic data only. Nothing here
has run on a real AWS account and the Terraform was never applied.

## How it works

- An EventBridge rule on `batches/<batch_id>/manifest.json` calls the `on_landing` Lambda. It
  compares the S3 SHA-256 checksum of each file with the manifest and starts one Step Functions
  execution per batch. The execution name comes from the manifest hash, so a repeated event is a
  duplicate and starts nothing.
- The state machine runs a quality gate (12 error level checks and a warning for duplicate
  payments), copies the files to bronze, runs a Glue job that writes Parquet to silver, and swaps
  the silver tables. A failing batch takes a reject path.
- Seven gold views for Athena are plain SQL files, run and checked in DuckDB against a pure Python
  sum of the landing CSV.
- Terraform describes four buckets, a KMS key, the Glue catalog, the Athena workgroup, five Lambda
  functions, the Glue job, the state machine and seven least privilege IAM roles. It is checked with
  `terraform test` on mock providers, tflint and checkov.
- The handlers are plain Python, tested with moto for S3 and Step Functions.

## How to run it

You need uv and make. The demo needs no AWS account.

```
make setup
make demo
make demo-rejected
```

Then open `demo/out/report.html` and `demo/out/report-rejected.html`. `make all` runs every
check. Its Terraform targets need terraform 1.7 or newer, and tflint and checkov at the versions
in `tools.pins`.

## What it shows

- Data quality checks with planted errors: a clean synthbiz seed 42 batch passes, and every
  planted error is flagged with its exact count (tests/test_quality.py).
- A measured scan size: for `fct_trial_balance_monthly`, CSV reads 450716 bytes for all periods
  and Parquet reads 3536 bytes for one period. `make reproduce` recomputes the numbers and fails if
  one differs. The README explains why this is a scan ratio and not a cost saving.
- Least privilege IAM per Lambda and job, written down in docs/iam.md.
- A terraform guard script so the make targets never apply anything.
- 100 percent branch coverage on `src` and `demo`, ruff and mypy strict, run in CI on every pull
  request.

Status: version 0.1.0, not released. Changes are in CHANGELOG.md.
