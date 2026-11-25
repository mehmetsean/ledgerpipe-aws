# Design

Status: early build. This file describes the planned design. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is planned to be one example that can be checked without an AWS account.

## Constraints

- No AWS account, no cloud spend, no paid tool.
- Handlers use the standard library plus boto3 and botocore, which the Lambda Python runtime provides. The minimum Lambda runtime is Python 3.12.
- Every claim has a check a reader can run.

## Module boundaries

- `ledgerpipe.schema`: table and column specs copied from synthbiz. Exists today.
- `ledgerpipe.planting`: exists today. Plants a counted set of quality errors into a batch with a seed, because synthbiz output has none.
- `ledgerpipe.checksum`: exists today. Turns the S3 `ChecksumSHA256` value into hex and rejects composite values.
- `ledgerpipe.landing`, `manifest`: exist today. `landing` reads one landed CSV table and raises `LandingError` on a bad header, a bad row, bad UTF-8 or a csv error. `manifest` parses the synthbiz `manifest.json` file list and compares it with the files present.
- `ledgerpipe.quality`: exists today. Runs the accounting checks in one pass over the rows (memory grows with the number of distinct keys) and returns one result per check and table, with a severity. Only error-level failures block a batch.
- `ledgerpipe.transform`: exists today. Casts one CSV row to typed values and writes Parquet, with an optional partition column. Memory grows with the number of rows, because rows are grouped before writing.
- `sql/gold`: exists today. Seven view files that run in DuckDB over the silver Parquet in the tests and parse with sqlglot in the Trino dialect.
- `ledgerpipe.glue_job`: planned. A thin wrapper that calls `transform`.
- `ledgerpipe.asl`: exists today. `load_definition` reads the template with its placeholders filled, `validate` lists structural problems and `walk` returns the states visited for a set of task outcomes. Bad files and bad shapes raise `AslError`. See [orchestration.md](orchestration.md).
- `ledgerpipe.steps`: exists today. Small functions the Airflow DAG calls for the steps that have no Python function yet: bronze and silver locations, the gold file list, the branch after the quality gate and a failing stop task.
- `ledgerpipe.cost`: exists today. Itemized cost estimate from a dated price file `prices.toml`, in `Decimal`. It applies the Athena per-query minimum and the Glue minimum billed duration, and shows the KMS key apart as a fixed monthly item. Output is labeled an estimate. See [cost.md](cost.md).
- `ledgerpipe.handlers`: exist today, tested with moto only, never run on real AWS. Each module has `handler(event, context)` with `TypedDict` shapes, and `handlers.clients.get_client` returns a boto3 client (tests put moto clients in `OVERRIDES`).
  - `on_landing` reads the manifest of a `batches/<batch_id>/manifest.json` event, calls HEAD on each listed file, turns `ChecksumSHA256` into hex with `checksum.sha256_hex` and compares with `manifest.missing_files`. A missing file, a wrong hash or a missing or multipart checksum is named in `problems` and nothing starts. Otherwise it starts the execution `batch-<batch_id>-<first 12 hex of the manifest sha256>`. It describes that execution first and returns `duplicate` if it exists (a closed execution with the same name counts too, tested after `stop_execution`), and it also treats `ExecutionAlreadyExists` as `duplicate`. Two events at the same moment can both pass the describe step, and then Step Functions decides. AWS documents the behavior of a repeated start (see spec.md, Data flow step 2), but only moto was tested here. Reads at most 1 MB of manifest.
  - `quality_gate` lists the batch prefix, streams each table CSV through `landing.read_table` into `quality.run_checks` and writes `runs/<batch_id>/quality.json` to the report bucket. When an error-level check fails, or a table cannot be read (`error` holds the reason, cut to 200 characters, and the counts show `blocking` 1 with no checks), it copies the batch to `rejected/<batch_id>/` in the landing bucket and returns `passed` false. Rows are read as a stream; memory grows with the distinct keys, as in `quality`. Keys under `rejected/<batch_id>/` that are not in the batch are deleted, so a rerun leaves no stale file. `copy_object` handles objects up to 5 GB; larger files would need a multipart copy, which is not built. Batch size was not tested beyond the small synthbiz batches.
  - `run_report` checks the event (status, counts, ISO times with a zone, finish not before start) and writes `runs/<batch_id>/report.json`. The check counts in the report are the ones passed in the event, not per-check results, and the cost estimate is planned. `counts` may be left out or null only when `status` is `failed`; the report then holds `"counts": null`. Times may end in `Z`. The handlers need Python 3.12 or newer on Lambda, because `datetime.fromisoformat` accepts `Z` from 3.11 and the tests run on 3.12.
  - Bad events raise `HandlerError` and nothing else. An AWS error other than a missing object becomes a `HandlerError` that names the operation and the error code only, with no ARN or account id. Lambda environment: `STATE_MACHINE_ARN` and `LAKE_BUCKET` for `on_landing`. When `LANDING_BUCKET` or `LAKE_BUCKET` is set, the bucket names in an event must equal them (`on_landing`: landing bucket; `quality_gate`: both; `run_report`: report bucket). The IAM policy must still limit access to the project buckets.
  - `make glue39` does not run the handler tests, because the handlers target the Lambda runtime (Python 3.12) and not the Glue Python 3.9 shell.
  - `handlers.clients.OVERRIDES` is a test hook and is never set in handler code. boto3 is provided by the Lambda Python runtime and is not packaged.
  - IAM needs: `states:StartExecution` and `states:DescribeExecution`; `s3:GetObject` (HEAD included, with `ChecksumMode`) on `batches/*` and `s3:ListBucket` on `batches/*` for `on_landing` and `quality_gate`; `s3:PutObject` on `runs/*` in the report bucket; `s3:PutObject` and `s3:DeleteObject` on `rejected/*`, `s3:ListBucket` on `rejected/*` and `s3:GetObject` on `batches/*` as the copy source for `quality_gate`.

## Gold SQL

Problem: the gold views are meant for Athena, which cannot run in this repo. Options: (a) run the SQL in DuckDB, which executes it over the same Parquet files; (b) transpile with sqlglot and compare text, which proves nothing about results. Chosen: (a) for results and sqlglot with the Trino dialect as a syntax check only. To stay close to both engines the files use `CAST`, `date_diff('day', ...)`, `INTERVAL '1' MONTH`, window sums and `CASE`, with no engine specific functions. Costs: the dialects still differ, so a DuckDB pass is not a Trino pass.

The trial balance groups journal lines by account and period; aging joins every invoice dated on or before each month end and filters open ones, cost months x invoices. Gold views use an inner join to the chart of accounts, so a line with an unknown account is left out; the quality gate is planned to run the quality checks before any load, and today `foreign_key_resolves` already flags such a line. Check: `.venv/bin/pytest --no-cov tests/test_gold.py tests/test_transform.py tests/test_quality.py`.

## Caller duties

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).
