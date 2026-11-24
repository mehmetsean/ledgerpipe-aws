# ledgerpipe-aws spec (v0.1)

Status: early build. Built so far: `schema.py`, `landing.py` and `manifest.py`, with tests. Every other feature below is planned, not built.

## Problem

A finance data pipeline on AWS has many moving parts: buckets, a catalog, a transform job, a query engine, a trigger, an orchestrator and the IAM that ties them together. A reader who wants to see a tested, least privilege layout for ledger data, with accounting checks before load and an estimate of what one run costs, has to build it from scratch.

ledgerpipe-aws is planned to be that layout. Terraform describes the AWS side. Plain Python holds the logic (quality checks, transform, handlers, cost estimate). Every claim is planned to have an offline check: moto for AWS API calls, direct handler calls, a walk of the state machine definition, DuckDB running the same view SQL on the same Parquet files, and `terraform validate`, `terraform test` with mock providers, tflint and checkov for the infrastructure. No AWS account is used. The code has never run on a real AWS account; the README is planned to say so in its first section.

## User

- Data engineers and analytics engineers who want a small, checkable AWS pipeline pattern for finance data.
- Trainers who need a runnable example with known synthetic data and known planted problems.
- Teams who want to use the pattern commercially (license section below).

## Planned scope (v0.1)

1. Terraform (required_version >= 1.7 for mock providers; AWS and archive providers pinned at build time):
   - S3 buckets: `landing`, `lake` (bronze and silver prefixes), `athena-results`, `access-logs`. Public access blocked, versioning on, SSE-KMS with one customer managed key with rotation, TLS-only bucket policies, lifecycle rules that expire noncurrent object versions, objects tagged `superseded=true` and old query results. No rule expires a current batch prefix by age.
   - Glue catalog: databases `ledger_bronze`, `ledger_silver`, `ledger_gold`; one table per synthbiz table in bronze (CSV) and silver (Parquet).
   - Glue job `ledgerpipe-transform` (Python shell type): bronze CSV to silver Parquet.
   - Athena workgroup `ledgerpipe` with enforced settings, encrypted result location and a bytes-scanned cutoff per query.
   - Airflow DAG file `dags/ledgerpipe_run.py` (not deployed; it calls the same Python functions as the Lambdas and Glue job and is tested offline, see Tests).
   - Lambda functions: `on_landing` (trigger), `quality_gate`, `run_report`. Stdlib only, zipped with the archive provider.
   - EventBridge: S3 EventBridge notifications on `landing`; one rule matching `manifest.json` object creation, target `on_landing`.
   - Step Functions state machine `ledgerpipe-run` (ASL JSON from a template file).
   - IAM: one role per function, job and state machine; policies built with `aws_iam_policy_document`, naming exact bucket prefixes, table ARNs and function ARNs. No `*` action and no `*` resource except where an AWS API accepts no resource ARN; each such case is listed with a reason in docs/iam.md.
2. Data quality checks as plain Python on the landing CSV, before any load.
3. Gold layer as Athena views (`sql/gold/*.sql`), created by the state machine after each load.
4. Cost note per run: an itemized estimate from measured usage and a dated price file.
5. A local run of the whole flow with no AWS account (demo section).

## Non-goals

- No deploy to a real account, no remote state backend, no CI deploy job.
- No Spark, no Delta Lake, no row-level MERGE. No streaming.
- No deployed Airflow or MWAA. The DAG file is planned to be tested offline only; docs/orchestration.md maps each state to a DAG task.
- No LocalStack dependency (its Glue and Athena support needs a paid plan per https://docs.localstack.cloud/aws/licensing/ as read on 2026-11-24).
- No real or employer data, no real account ids or ARNs. Placeholders only.

## Data flow and naming

Every step below is planned, not built.

One batch = one synthbiz dataset (`synthbiz generate --format csv`, the ten tables, labels.csv and manifest.json; check: `python -m synthbiz generate --help` at the pinned tag). Column names are planned to be copied from `synthbiz.schema.columns()` at the pinned tag, and a test compares them with the CSV header row.

1. Upload to `s3://<landing>/batches/<batch_id>/`; manifest.json is uploaded last and marks the batch complete.
2. EventBridge rule fires `on_landing`. It reads the manifest, checks every listed file exists with the listed SHA-256 (S3 `ChecksumSHA256` set at upload, so no file bytes are read), and starts `ledgerpipe-run` with execution name `batch-<batch_id>-<first 12 hex of the manifest sha256>`. `batch_id` must match `[a-z0-9-]{1,40}`. A second execution with the same name is planned to be rejected, which a moto test is planned to confirm, so a repeated event starts nothing. A fixed batch re-uploaded under the same `batch_id` has a different manifest hash, so it gets a new name.
3. State machine: `QualityGate` (Lambda) then `Choice`. On error-level failures: copy the batch to `landing/rejected/<batch_id>/`, write the check report, end in `Fail`. On pass: `CopyToBronze` (Lambda copy to `lake/bronze/<table>/batch_id=<id>/`), `Transform` (Glue `startJobRun.sync`), `SwapSilver` (Glue UpdateTable points each unpartitioned silver table at the new batch prefix; for `journal_lines`, which is partitioned by `period`, it runs BatchCreatePartition or BatchUpdatePartition so every partition location points at the new batch, and tags the old prefix `superseded=true`), `CreateViews` (Athena `startQueryExecution.sync`, one per gold file, in a Map state), `RunReport` (Lambda writes `runs/<batch_id>/report.json` with counts, check results, timings and the cost estimate). Catch blocks on every Task route to a failure report.
4. Layers. Bronze: CSV as landed, immutable, one prefix per batch. Silver: typed Parquet, `journal_lines` partitioned by `period`. Gold: views `fct_gl_line`, `fct_trial_balance_monthly`, `rpt_income_statement_monthly`, `rpt_balance_sheet_monthly`, `rpt_ar_aging`, `rpt_ap_aging`, `dim_account`.

## Design and trade-offs

Each item is a design decision for planned behavior, not built behavior.

- Orchestrator. (a) Airflow: managed Airflow on AWS bills for its environment while it exists (https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/), and local Airflow is a larger install for a check that runs on every change. (b) Chosen: Step Functions, defined in Terraform, triggered by EventBridge, least privilege per state. Its ASL is JSON, so a test can walk it offline.
- Trigger. (a) S3 to Lambda notification per object: one event per file, needs batch assembly logic. (b) Chosen: EventBridge on the manifest object only, then a Lambda completeness check. One event per batch, idempotent by execution name.
- Landing format. (a) Parquet: a quality check in Lambda would need a third-party Parquet reader, which this design avoids in Lambda. (b) Chosen: CSV in landing, checked with the stdlib `csv` module; Parquet starts at silver.
- Quality failure policy. (a) Row-level quarantine: partial loads break ledger balance. (b) Chosen: reject the whole batch on any error-level check; warn-level checks are reported and do not block.
- Transform job. (a) Glue Spark job: heavier than needed for ten small tables. (b) Chosen: Glue Python shell with pyarrow. Shared code avoids syntax newer than the Glue Python version (set explicitly in Terraform and confirmed against the AWS Glue docs at build time); `make all` is planned to run the transform tests under that version with uv. The library set is planned to be confirmed against the AWS Glue docs at build time; if pyarrow is not provided, the job ships a pinned wheel.
- Load pattern. (a) Overwrite silver in place: readers can see a half-written table. (b) Chosen: write a new batch prefix, then swap the Glue table location; the old prefix is planned to stay until the lifecycle rule removes it, so rollback is planned to be one UpdateTable call.
- Gold. (a) Materialized Parquet: one more job to run. (b) Chosen: Athena views over silver. The same SQL files are planned to run in DuckDB for tests. Views are created by the state machine, not Terraform.
- Encryption. (a) SSE-S3: no key cost. (b) Chosen: one customer managed KMS key with rotation; its fixed monthly charge is part of the cost note.
- Bronze CSV catalog tables. Embedded newlines are risky in CSV catalog tables, so bronze tables are planned to be for lineage and to exclude free-text fields (`memo`); silver is the query layer.
- Money stays in integer cents through silver; gold views are planned to divide by 100 only in display columns.

## Modules and typed public APIs (src/ledgerpipe/)

`schema.py`, `landing.py` and `manifest.py` are built. Every other module below is planned, not built.

- `schema.py`: `TABLES: Mapping[str, TableSpec]`; `@dataclass(frozen=True) class TableSpec(name: str, columns: tuple[Column, ...], primary_key: tuple[str, ...], foreign_keys: Mapping[str, str])`; `def columns(table: str) -> list[str]`.
- `landing.py`: `class LandingError(ValueError)`; `def read_table(stream: TextIO, table: str) -> Iterator[dict[str, str]]` (header must equal the spec; bad UTF-8, `csv.Error`, missing or extra columns, wrong field counts, duplicate header names, a byte order mark and oversize fields raise `LandingError` with the table and line; an unknown table raises on the call; the caller opens the file with `encoding="utf-8", newline=""` and sets size caps).
- `manifest.py`: `@dataclass(frozen=True) class BatchManifest(batch_id: str, files: Mapping[str, str])`; `def parse_manifest(text: str, batch_id: str) -> BatchManifest` (the synthbiz manifest has no batch id, so the caller passes the one from the upload prefix); `def missing_files(m: BatchManifest, present: Mapping[str, str]) -> list[str]` (sorted names that are absent or have a different SHA-256); `ManifestError(ValueError)` for bad JSON, duplicate keys, wrong shape, missing keys or a bad id, file name or digest. Echoed values in messages are cut to 80 characters.
- `quality.py`: `@dataclass(frozen=True) class CheckResult(name: str, table: str, severity: Literal["error", "warn"], failed_rows: int, sample_ids: tuple[str, ...])`; `def run_checks(tables: Mapping[str, Iterable[Mapping[str, str]]]) -> list[CheckResult]`; `def is_blocking(results: Sequence[CheckResult]) -> bool`. Checks: header match, non-empty tables, primary key unique and not null, foreign keys resolve, integer cents parse and are not negative where the schema says so, `period` is `YYYY-MM`, every `je_id` has debits equal to credits, subledger amounts tie to their journal entry.
- `transform.py`: `def cast_row(table: str, row: Mapping[str, str]) -> dict[str, object]`; `def write_parquet(table: str, rows: Iterable[Mapping[str, str]], out_dir: Path, partition_by: str | None = None) -> list[Path]`.
- `glue_job.py`: `def main(argv: Sequence[str]) -> int` (thin wrapper: S3 paths in, `transform` calls, exit code).
- `handlers/on_landing.py`, `handlers/quality_gate.py`, `handlers/run_report.py`: each `def handler(event: Mapping[str, Any], context: object) -> dict[str, Any]`, with input and output shapes as `TypedDict`s; boto3 clients passed in through a small factory so tests inject moto clients.
- `asl.py`: `def load_definition(path: Path, subs: Mapping[str, str]) -> dict[str, Any]`; `def validate(defn: Mapping[str, Any]) -> list[str]`; `def walk(defn: Mapping[str, Any], outcomes: Mapping[str, str]) -> list[str]` (returns the visited state names for a given set of task outcomes).
- `cost.py`: `@dataclass(frozen=True) class Prices` (loaded from `prices.toml`, each line with source URL, region and date); `@dataclass(frozen=True) class RunUsage(lambda_gb_seconds: Decimal, lambda_requests: int, sfn_transitions: int, glue_dpu_seconds: Decimal, athena_bytes: Sequence[int], s3_puts: int, s3_gets: int)`; `def estimate(usage: RunUsage, prices: Prices) -> CostEstimate` (itemized, `Decimal`, applies per-query minimum bytes and minimum billed durations as listed in `prices.toml`).

## Algorithm complexity

These bounds are design targets for planned code, not measured.

N landing rows in total, E journal entries, K key values, P periods, I open invoices, S states and T transitions in the ASL. Quality checks: one streaming pass, O(N) time; memory O(K) for the key and foreign-key sets plus O(E) for entry totals, total across all tables. Manifest completeness: O(files). Transform: O(N) cast and write; partitioning by period is a hash bucket, O(N). ASL validate: O(S + T) reachability by BFS; walk: O(path length). Gold views: trial balance is one hash aggregate, O(N); aging joins open invoices to month ends, O(I P). Cost estimate: O(queries).

## Tests

The landing reader and manifest parser tests are built. Every other item in this section is planned, not built.

- moto: S3 (landing, copy, rejected prefix), Glue catalog (create and get databases and tables, UpdateTable swap), Athena (workgroup create and get, `start_query_execution` call shape only), Step Functions (create and `start_execution`, duplicate execution name rejected, confirmed at build time), EventBridge (rule and target creation only).
- Direct handler calls in pytest with sample S3 EventBridge event JSON and moto clients: complete batch starts one execution; missing file or bad hash starts none and names the file; repeated event starts nothing new.
- Airflow DAG: `DagBag` import has no errors, the graph has no cycle, task order matches the state machine order, each task calls a function from `src/ledgerpipe`. apache-airflow is a pinned dev extra; no server runs.
- Data quality naming: each check in `quality.py` is listed in docs/quality.md with the matching Great Expectations expectation name (a text mapping, not a dependency).
- Silver swap: a moto test reads the partition locations after the swap and asserts every one points at the new batch.
- ASL walk: every target state exists, every state is reachable, every Task has a Catch, every path ends in Succeed or Fail, no cycles; walks for pass, quality fail, Glue fail and Athena fail end in the expected state.
- DuckDB proof: `sql/gold/*.sql` run in DuckDB over the Parquet from `transform.write_parquet`. Expected values come from an independent pure Python sum over the landing CSV and from a hand-derived five-entry fixture written next to the test. Each gold file also parses with sqlglot in the Trino dialect (a parse check only).
- Terraform: `terraform fmt -check`, `terraform validate`, `terraform test` with `mock_provider "aws"` and `command = plan` (assert public access blocks, KMS encryption, versioning, workgroup enforcement, the lifecycle rule filters (none expires a current batch prefix), IAM `statement` input blocks without `*` actions (asserted on the inputs, because the rendered JSON is a mock string under `mock_provider`), EventBridge pattern on `manifest.json`), tflint with the AWS ruleset pinned, checkov with `--skip-download`; every skipped check is listed in `.checkov.yaml` with a reason.
- Property tests (hypothesis): random balanced entries pass; changing one line by one cent fails exactly that `je_id`; duplicated primary keys are counted exactly; `read_table` round-trips any field text (commas, quotes, newlines, non-ASCII) written by `csv.writer` (built); malformed input (bad UTF-8, short rows, wrong header) raises `LandingError` and nothing else (built); `cast_row` then Parquet then read back equals the input.
- Planted problems: run the checks on synthbiz output with anomalies on; each error-level check that targets a labeled anomaly type is planned to flag rows, asserted with a row count above zero.
- Regression: golden counts per table for one seed, with hand-derived totals beside them; cost estimate on a fixed `RunUsage` against a hand-computed value.
- Coverage target: 90 percent lines for `src/`.

## Benchmark (benchmarks/run.py)

Planned, not built.

Inputs: synthbiz seed 42, sizes small, medium and large, 12 and 36 months. Equality is planned to be asserted before any number is reported.
1. Quality checks: streaming stdlib pass versus a pandas baseline that loads every table and runs the same checks. Metrics: median wall time of 5 runs, peak memory (tracemalloc), same results.
2. Bytes scanned (the Athena cost driver): for each gold view, bytes read from CSV (whole files, the baseline) versus Parquet column chunks for the referenced columns, and versus Parquet with a one-period filter on the partitioned table. Bytes come from Parquet metadata; Athena's own accounting may differ.
Output: docs/benchmark.md with the table, machine line and exact commands.

## README numbers

`scripts/reproduce_readme.py --check` is planned to print every number in the README and to fail if one differs. `make all` is planned to run it. The headline number is planned to be the bytes-scanned ratio of CSV to partitioned Parquet for one gold view on the seed 42 medium dataset. docs/benchmark.md is planned to say the pandas baseline compares time and memory only and is not the AWS cost driver; the bytes table comes first.

## Cost note per run

`run_report` is planned to write an itemized estimate: Lambda GB-seconds and requests, Step Functions transitions, Glue DPU time with its minimum billed duration, Athena bytes per query with the per-query minimum, S3 requests, plus fixed monthly items (KMS key) shown apart. Prices come from `prices.toml`, one line per price with source URL, region and the date it was read. Output is labeled an estimate. In the local run, usage numbers come from local timings and file sizes, so they are not AWS measurements.

## Demo

`make demo` is planned to run one batch end to end with no account: synthbiz writes a batch, moto S3 holds it, `on_landing` is called directly, `asl.walk` drives local stand-ins for each Task (the same Python functions the Lambdas and Glue job call), DuckDB serves the gold views. Output: a static HTML run report (checks, row counts, gold tables, cost estimate) using the `:root` design token block copied from the synthbiz demo, readable on a phone, keyboard reachable, no external calls, checked with the browser check script at desktop and phone sizes. A second command runs a batch with a planted unbalanced entry and shows the rejected path. Every page says "synthetic data".

## CI

The README is planned to say which checks ran locally. One workflow, `ci.yml`, is planned to run the same commands as `make all`: ruff, mypy strict on `src/`, pytest with coverage, the DuckDB proof, terraform fmt, validate and test, tflint, checkov, and the benchmark in quick mode (equality only). Tool versions (Terraform, tflint, ruleset, checkov, Python) are planned to be pinned in one file and checked by `make all`. Python setup uses uv.

## Planned module order

1. Scaffold, pins, schema from synthbiz.
2. Landing reader and manifest, with property tests (built).
3. Quality checks, with property tests and planted problems.
4. Transform to Parquet and the DuckDB gold proof.
5. Cost estimate and prices file.
6. Handlers with moto.
7. ASL file, walker and Airflow DAG.
8. Terraform storage, catalog and Athena, with terraform test.
9. Terraform compute, orchestration and IAM, with terraform test.
10. tflint, checkov and the check pins.
11. Benchmark and reproduce script.
12. Local demo and run report.
13. Docs, README limits and final CI.

## Decisions

See docs/adr.

## Repo layout

Target layout. Only `schema.py`, `landing.py`, `manifest.py` and their tests exist today.

```
dags/                  ledgerpipe_run.py (Airflow, not deployed)
src/ledgerpipe/        schema, landing, manifest, quality, transform, glue_job, asl, cost, handlers/
sql/gold/              one view per file, shared by Athena and DuckDB
infra/                 main.tf, variables.tf, outputs.tf, versions.tf
infra/modules/         storage, catalog, compute, orchestration, athena, iam
infra/statemachine/    ledgerpipe-run.asl.json.tftpl
infra/tests/           *.tftest.hcl
tests/                 unit, property, moto, asl, duckdb, regression
benchmarks/            run.py, pandas_baseline.py
demo/                  run_local.py, report template
docs/                  design.md, iam.md, orchestration.md, cost.md, benchmark.md, adr/
prices.toml  Makefile  pyproject.toml  .tflint.hcl  .checkov.yaml
LICENSE  README.md  DATA.md  THIRD_PARTY_NOTICES.md
```

## Honest limits

Limits that name a test or check describe planned work, not built work.

- Never ran on a real AWS account. No `terraform apply`, no real Lambda, Glue, Athena or Step Functions run.
- View SQL is planned to be proven in DuckDB, whose dialect is close to but not the same as Athena's Trino engine. The moto Athena tests are planned to check call shapes only.
- The Glue job and the state machine are planned to be checked by direct function calls and the ASL walk, not by running them in moto.
- S3 to EventBridge delivery is not tested; handlers get sample event JSON.
- Terraform mock providers return fake values; a passing plan does not prove apply works or that IAM allows every call at runtime. No IAM policy simulation is done.
- Cost figures are estimates from a dated price file and local usage, not a bill.
- Glue Python shell may lag the local Python version; shared code is planned to be tested under the Glue version only if it is available through uv.
- Lambda size and time limits are planned to be checked only against local batch sizes.

## Data and license

Synthetic data only, from synthbiz at a pinned tag; DATA.md records its license and the check command. All rights reserved by Mehmet Tuzunkan. LICENSE is an exact copy of the project template with the creation year; pyproject uses `license = "LicenseRef-Proprietary"` and `license-files = ["LICENSE"]`. README License section: "All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan". Run reports and sample output carry the same notice. Outside code contributions are not accepted; bug reports by issue are fine. Third-party tools keep their own licenses, listed in THIRD_PARTY_NOTICES.md from installed metadata. Not affiliated with Amazon Web Services.

## Disclaimer

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance. Quality check output is an analysis of synthetic data, not an audit, review or compilation.
