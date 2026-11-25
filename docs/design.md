# Design

Status: early build. This file describes the planned design. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is planned to be one example that can be checked without an AWS account.

## Constraints

- No AWS account, no cloud spend, no paid tool.
- Lambda code is planned to use the standard library only.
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
- `ledgerpipe.handlers`: planned. The three Lambda functions.
- `ledgerpipe.asl`: planned. Load and walk the state machine definition.
- `ledgerpipe.cost`: exists today. Itemized cost estimate from a dated price file `prices.toml`, in `Decimal`. It applies the Athena per-query minimum and the Glue minimum billed duration, and shows the KMS key apart as a fixed monthly item. Output is labeled an estimate. See [cost.md](cost.md).

## Gold SQL

Problem: the gold views are meant for Athena, which cannot run in this repo. Options: (a) run the SQL in DuckDB, which executes it over the same Parquet files; (b) transpile with sqlglot and compare text, which proves nothing about results. Chosen: (a) for results and sqlglot with the Trino dialect as a syntax check only. To stay close to both engines the files use `CAST`, `date_diff('day', ...)`, `INTERVAL '1' MONTH`, window sums and `CASE`, with no engine specific functions. Costs: the dialects still differ, so a DuckDB pass is not a Trino pass.

The trial balance groups journal lines by account and period; aging joins every invoice dated on or before each month end and filters open ones, cost months x invoices. Gold views use an inner join to the chart of accounts, so a line with an unknown account is left out; the quality gate is planned to run the quality checks before any load, and today `foreign_key_resolves` already flags such a line. Check: `.venv/bin/pytest --no-cov tests/test_gold.py tests/test_transform.py tests/test_quality.py`.

## Caller duties

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).
