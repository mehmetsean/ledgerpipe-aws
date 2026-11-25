# Design

Status: early build. This file describes the planned design. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is planned to be one example that can be checked without an AWS account.

## Constraints

- No AWS account, no cloud spend, no paid tool.
- Handlers use the standard library plus boto3 and botocore. Whether the Lambda package ships them or relies on the runtime copy is not decided.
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
- `ledgerpipe.asl`: planned. Load and walk the state machine definition.
- `ledgerpipe.cost`: exists today. Itemized cost estimate from a dated price file `prices.toml`, in `Decimal`. It applies the Athena per-query minimum and the Glue minimum billed duration, and shows the KMS key apart as a fixed monthly item. Output is labeled an estimate. See [cost.md](cost.md).

- `ledgerpipe.handlers`: exist today, tested with moto only, never run on real AWS. Each module has `handler(event, context)` with `TypedDict` shapes, and `handlers.clients.get_client` returns a boto3 client (tests put moto clients in `OVERRIDES`).
  - `on_landing` reads the manifest of a `batches/<batch_id>/manifest.json` event, calls HEAD on each listed file, turns `ChecksumSHA256` into hex with `checksum.sha256_hex` and compares with `manifest.missing_files`. A missing file, a wrong hash or a missing or multipart checksum is named in `problems` and nothing starts. Otherwise it starts the execution `batch-<batch_id>-<first 12 hex of the manifest sha256>`. It describes that execution first and returns `duplicate` if it exists, and it also treats `ExecutionAlreadyExists` as `duplicate`. Two events at the same moment can both pass the describe step, and then Step Functions decides. moto returns the first execution again for the same name and input, so the describe step is what makes the repeat visible in the tests; what real Step Functions does for a repeated start was not checked. Needs `states:DescribeExecution` next to `states:StartExecution` when the IAM policy is written. Reads at most 1 MB of manifest.
  - `quality_gate` lists the batch prefix, streams each table CSV through `landing.read_table` into `quality.run_checks` and writes `runs/<batch_id>/quality.json` to the report bucket. When an error-level check fails, or a table cannot be read (`error` holds the reason and the counts are zero), it copies the batch to `rejected/<batch_id>/` in the landing bucket and returns `passed` false. Rows are read as a stream; memory grows with the distinct keys, as in `quality`.
  - `run_report` checks the event (status, counts, ISO times with a zone, finish not before start) and writes `runs/<batch_id>/report.json`. It does not write the cost estimate yet.
  - Bad events raise `HandlerError` and nothing else; AWS errors other than a missing object pass through. Lambda environment: `STATE_MACHINE_ARN` and `LAKE_BUCKET` for `on_landing`.

## Gold SQL

Problem: the gold views are meant for Athena, which cannot run in this repo. Options: (a) run the SQL in DuckDB, which executes it over the same Parquet files; (b) transpile with sqlglot and compare text, which proves nothing about results. Chosen: (a) for results and sqlglot with the Trino dialect as a syntax check only. To stay close to both engines the files use `CAST`, `date_diff('day', ...)`, `INTERVAL '1' MONTH`, window sums and `CASE`, with no engine specific functions. Costs: the dialects still differ, so a DuckDB pass is not a Trino pass.

The trial balance groups journal lines by account and period; aging joins every invoice dated on or before each month end and filters open ones, cost months x invoices. Gold views use an inner join to the chart of accounts, so a line with an unknown account is left out; the quality gate is planned to run the quality checks before any load, and today `foreign_key_resolves` already flags such a line. Check: `.venv/bin/pytest --no-cov tests/test_gold.py tests/test_transform.py tests/test_quality.py`.

## Caller duties

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).
