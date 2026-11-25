# ledgerpipe-aws spec (v0.1)

Status: early build. Built so far: the three handlers (tested with moto only), `schema.py`, `landing.py`, `manifest.py`, `planting.py`, `checksum.py`, `quality.py`, `transform.py` and `cost.py` with `prices.toml`, `asl.py` with `steps.py`, the state machine template, the Airflow DAG file, the Terraform for the buckets, the key, the catalog and the Athena workgroup, the seven gold view files in `sql/gold`, and their tests, with the Python 3.9 check `make glue39`. Every other feature below is planned, not built.

## Problem

A finance data pipeline on AWS has many moving parts: buckets, a catalog, a transform job, a query engine, a trigger, an orchestrator and the IAM that ties them together. A reader who wants to see a tested, least privilege layout for ledger data, with accounting checks before load and an estimate of what one run costs, has to build it from scratch.

ledgerpipe-aws is planned to be that layout. Terraform describes the AWS side. Plain Python holds the logic (quality checks, transform, handlers, cost estimate). Every claim is planned to have an offline check: moto for AWS API calls, direct handler calls, a walk of the state machine definition, DuckDB running the same view SQL on the same Parquet files, and `terraform validate`, `terraform test` with mock providers, tflint and checkov for the infrastructure. No AWS account is used. The code has never run on a real AWS account; the README is planned to say so in its first section.

## User

- Data engineers and analytics engineers who want a small, checkable AWS pipeline pattern for finance data.
- Trainers who need a runnable example with known synthetic data and known planted problems.
- Teams who want to use the pattern commercially (license section below).

## Planned scope (v0.1)

1. Terraform (required_version >= 1.7 for mock providers; AWS provider pinned at build time; the archive provider is planned to be added with the Lambda packages):
   - Built, never applied: S3 buckets `landing`, `lake` (bronze and silver prefixes), `athena-results`, `access-logs`. Public access blocked, versioning on, SSE-KMS with one customer managed key with rotation (`access-logs` uses SSE-S3, see docs/design.md), TLS-only bucket policies (TLS 1.2 or newer), `BucketOwnerEnforced` ownership, lifecycle rules that expire noncurrent object versions, objects tagged `superseded=true` expire 7 days after the object was created, and old query results. No other rule expires a batch prefix by age.
   - Built, never applied: Glue catalog, databases `ledger_bronze`, `ledger_silver`, `ledger_gold`; one table per synthbiz table in bronze (CSV) and silver (Parquet).
   - Glue job `ledgerpipe-transform` (Python shell type, Python 3.9): bronze CSV to silver Parquet.
   - Built, never applied: Athena workgroup `ledgerpipe` with enforced settings, encrypted result location and a bytes-scanned cutoff per query.
   - Airflow DAG file `dags/ledgerpipe_run.py` (built, not deployed; its tasks call helpers in `src/ledgerpipe` that compute locations, and the real work is in the handlers; it is tested offline, see Tests).
   - Lambda functions: `on_landing` (trigger), `quality_gate`, `run_report`, and two planned functions that the state machine already names, `copy_to_bronze` and `swap_silver`. Standard library plus boto3 and botocore, planned to be zipped with the archive provider. The package relies on the boto3 copy in the Lambda Python runtime, minimum Python 3.12.
   - EventBridge: S3 EventBridge notifications on `landing`; one rule matching `manifest.json` object creation, target `on_landing`.
   - Step Functions state machine `ledgerpipe-run` (ASL JSON from a template file; the file is built, the Terraform that deploys it is planned).
   - IAM: one role per function, job and state machine; policies built with `aws_iam_policy_document`, naming exact bucket prefixes, table ARNs and function ARNs. No `*` action and no `*` resource except where an AWS API accepts no resource ARN; each such case is listed with a reason in docs/iam.md.
2. Data quality checks as plain Python on the landing CSV, before any load.
3. Gold layer as Athena views (`sql/gold/*.sql`), created by the state machine after each load. Definitions are in the Gold views section.
4. Cost note per run: an itemized estimate from measured usage and a dated price file.
5. A local run of the whole flow with no AWS account (demo section).

## Non-goals

- No deploy to a real account, no remote state backend, no CI deploy job.
- No Spark, no Delta Lake, no row-level MERGE. No streaming.
- No deployed Airflow or MWAA. The DAG file is tested offline only; docs/orchestration.md maps each state to a DAG task.
- No LocalStack dependency (its Glue and Athena support needs a paid plan per https://docs.localstack.cloud/aws/licensing/ as read on 2026-11-24).
- No real or employer data, no real account ids or ARNs. Placeholders only.

## Data flow and naming

Every step below is planned, not built, except that the state machine file for step 3 and its offline checks are built. In that file `quality_gate` already copies a rejected batch and writes the check report, so the reject path has one report state before `Fail`; docs/orchestration.md has the other choices.

One batch = one synthbiz dataset (`synthbiz generate --format csv`, the ten tables, labels.csv and manifest.json; check: `python -m synthbiz generate --help` at the pinned tag). Column names are planned to be copied from `synthbiz.schema.columns()` at the pinned tag, and a test compares them with the CSV header row.

1. Upload the whole synthbiz folder to `s3://<landing>/batches/<batch_id>/`, not only the CSV files: the ten table CSVs, `labels.csv`, `README.txt`, `data_dictionary.md` and `schema.json`. Every file is a single part `PutObject` with `ChecksumAlgorithm=SHA256` (S3 allows up to 5 GiB for one PutObject; check the file sizes with `wc -c` on any generated batch; limits: https://docs.aws.amazon.com/AmazonS3/latest/userguide/upload-objects.html). `manifest.json` is uploaded last and marks the batch complete. Check the file list: the `files` object in the `manifest.json` of any generated batch.
2. EventBridge rule fires `on_landing`. It reads the manifest, checks that every entry in the manifest `files` object exists with the listed SHA-256, whatever its extension, so `README.txt`, `data_dictionary.md` and `schema.json` are checked like the CSV files (S3 `ChecksumSHA256` set at upload, so no file bytes are read; `checksum.sha256_hex` turns the base64 value into hex and raises `ChecksumError` for a missing or composite value, which a multipart upload produces and which is not the file SHA-256; built, with moto tests for single part, multipart and no checksum), and starts `ledgerpipe-run` with execution name `batch-<batch_id>-<first 12 hex of the manifest sha256>`. `batch_id` must match `[a-z0-9-]{1,40}`. A second `StartExecution` with the same name starts no second execution in two cases, each with a moto test (built). Same name and same input as a running execution: Step Functions returns the running execution and no error (https://docs.aws.amazon.com/step-functions/latest/apireference/API_StartExecution.html, read 2026-11-24). Same name and a different input, or a closed execution with that name (names are reusable 90 days after close): `ExecutionAlreadyExists`, which `on_landing` catches and reports as already started. The moto tests agree with the AWS documentation here; real Step Functions was not run. A repeated event starts nothing either way. A fixed batch re-uploaded under the same `batch_id` has a different manifest hash, so it gets a new name.
3. The state machine file is built; the deployed flow is planned: `QualityGate` (Lambda) is planned to run first and a `Choice` after it. On error-level failures the flow is planned to copy the batch to `landing/rejected/<batch_id>/` (the `quality_gate` handler already does this), write the check report and end in `Fail`. On pass it is planned to run `CopyToBronze` (Lambda copy to `lake/bronze/<table>/batch_id=<id>/`), `Transform` (Glue `startJobRun.sync`), `SwapSilver` (Glue UpdateTable is planned to point each unpartitioned silver table at the new batch prefix; for `journal_lines`, which is partitioned by `period`, it is planned to run BatchCreatePartition or BatchUpdatePartition so every partition location points at the new batch, and to record the previous locations in the run report; for every unpartitioned silver table, and for the `journal_lines` partitions, every object of the old prefix is planned to be tagged `superseded=true` with one `PutObjectTagging` call per object), `CreateViews` (Athena `startQueryExecution.sync`, planned to run one query per gold file, in a Map state with `MaxConcurrency` 1 and the files in name order, because a view reads the views before it) and `RunReport` (the Lambda `run_report` is planned to write `runs/<batch_id>/report.json`; the handler is built with the check counts passed in the event and the timings, while the per-check results and the cost estimate are planned). In the file, every Task and the Map state has a Catch that routes to a failure report; a Choice and a Pass state cannot have one (docs/orchestration.md).
4. Layers. Bronze: CSV as landed, immutable, one prefix per batch. Silver: typed Parquet, `journal_lines` partitioned by `period`. Gold: views `fct_gl_line`, `fct_trial_balance_monthly`, `rpt_income_statement_monthly`, `rpt_balance_sheet_monthly`, `rpt_ar_aging`, `rpt_ap_aging`, `dim_account`.

## Gold views

Built: `sql/gold/` holds one file per view, `CREATE OR REPLACE VIEW ledger_gold.<name>`, numbered `01_` to `07_` so that name order is dependency order. Sources are the silver tables `ledger_silver.<table>`; amounts stay in integer cents, as in ADR 3. The tests run the same files in DuckDB, and no view has a display column. Whether Athena accepts them is not tested (see the limits).

- `dim_account`: one row per account from `chart_of_accounts`.
- `fct_gl_line`: one row per `journal_lines` row joined to `dim_account`, with `signed_cents` = `debit_cents - credit_cents` for `normal_balance = 'DEBIT'` and `credit_cents - debit_cents` for `'CREDIT'`. A positive value is a movement on the normal side of the account.
- `fct_trial_balance_monthly`: grain account and `period`, for every account in the chart and every period that has a journal line, with zeros for no activity, so a balance sheet can read every account at every period. Columns: `debit_cents`, `credit_cents` (sums for the period), `movement_cents` (sum of `signed_cents`) and `balance_cents` (running sum of `movement_cents` up to and including the period, signed by `normal_balance`). Per period, the sum of `debit_cents` equals the sum of `credit_cents`.
- `rpt_income_statement_monthly`: grain `period`. `revenue_cents` is the sum of `movement_cents` for `REVENUE` accounts, `expense_cents` the same for `EXPENSE` accounts, `net_income_cents` is `revenue_cents - expense_cents`.
- `rpt_balance_sheet_monthly`: grain `period` and `account_type` for `ASSET`, `LIABILITY` and `EQUITY` from `balance_cents`, plus a `CURRENT_EARNINGS` line equal to the cumulative `net_income_cents`, so assets equal liabilities plus equity plus current earnings.
- `rpt_ar_aging` and `rpt_ap_aging`: grain open invoice at each month end. The balance of an invoice at month end M is its `amount_cents` minus the sum of `ar_receipts` (or `ap_payments`) with a date on or before M, for invoices dated on or before M. An invoice is open when the balance is not zero, so an overpaid invoice (negative balance) is open too. `days_past_due` = M minus `due_date`. Month ends are the last days of the periods found in `journal_lines`. Columns: `period`, `month_end`, `invoice_id`, the customer or vendor id, `due_date`, `balance_cents`, `days_past_due`, `aging_bucket`. Buckets: `CURRENT` (0 days or less, including invoices not yet due), `DAYS_1_30`, `DAYS_31_60`, `DAYS_61_90` and `OVER_90` (91 or more). The sum of balances per month end equals the `AR_CONTROL` (or `AP_CONTROL`) account balance in `fct_trial_balance_monthly`, asserted in the DuckDB proof on two synthbiz batches.

## Design and trade-offs

Each item is a design decision for planned behavior, not built behavior.

- Orchestrator. (a) Airflow: managed Airflow on AWS bills for its environment while it exists (https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/), and local Airflow adds apache-airflow as a pinned dependency group. (b) Chosen: Step Functions, defined in Terraform, triggered by EventBridge, least privilege per state. Its ASL is JSON, so a test can walk it offline.
- Trigger. (a) S3 to Lambda notification per object: one event per file, needs batch assembly logic. (b) Chosen: EventBridge on the manifest object only, then a Lambda completeness check. One event per batch, idempotent by execution name.
- Landing format. (a) Parquet: a quality check in Lambda would need a third-party Parquet reader, which this design avoids in Lambda. (b) Chosen: CSV in landing, checked with the stdlib `csv` module; Parquet starts at silver.
- Quality failure policy. (a) Entry-level quarantine: move every line of a failing `je_id` to a quarantine prefix and load the rest. This keeps each loaded entry balanced, so balance alone is not the reason against it. (b) Chosen: reject the whole batch on any error-level check; warn-level checks are reported and do not block. Reasons: subledger tables tie to journal entries and to the control accounts, so loading without a quarantined entry leaves invoices or payments with no ledger entry and the gold ties fail; a duplicate primary key, an orphan foreign key or a bad period has no entry to move; and v0.1 has no path to repair and replay a quarantined entry. Entry-level quarantine is a possible later option, not planned.
- Transform job. (a) Glue Spark job: more setup than ten small tables need, not measured. (b) Chosen: Glue Python shell with pyarrow, on Python 3.9, the version the Python shell job type offers (https://docs.aws.amazon.com/glue/latest/dg/add-job-python.html, read 2026-11-24), set in Terraform. Shared modules use no syntax newer than 3.9, and `make glue39` runs their tests under Python 3.9 with uv; `make all` includes it (built for the modules that exist). The shared modules ship to the job as a zip in `--extra-py-files`. pyarrow is planned to ship as a pinned wheel in the same argument, since Python shell jobs on 3.9 take `.whl` and not `.egg` files.
- Load pattern. (a) Overwrite silver in place: readers can see a half-written table. (b) Chosen: write a new batch prefix, then swap the Glue table location; the old prefix is planned to stay until the lifecycle rule removes it. Rollback is planned as a sequence, not one call: one `UpdateTable` per unpartitioned silver table, and for `journal_lines`, which is partitioned by `period`, `BatchUpdatePartition` with at most 100 entries per call, so ceil(P / 100) calls for P partitions, then `DeleteObjectTagging` for each object of the restored prefix so the lifecycle rule keeps it. The sequence is not atomic: a reader between two calls can see a mix of batches. The IAM role for the swap and rollback needs `glue:UpdateTable`, `glue:BatchUpdatePartition`, `glue:BatchCreatePartition`, `glue:GetPartitions`, `s3:PutObjectTagging` and `s3:DeleteObjectTagging`, scoped to the silver table ARNs and the lake prefix, and listed in docs/iam.md. Rollback window: the lifecycle rule is planned to expire objects tagged `superseded=true` in the old prefix of every unpartitioned silver table and of the `journal_lines` partitions 7 days after the object was created (S3 counts the age from creation, not from the tag), so a batch superseded more than 7 days after it was written has about zero rollback window. `run_report` is planned to record the earliest expiry date of the old prefix. After the window, the only way back is to re-run the old batch from landing.
- Gold. (a) Materialized Parquet: one more job to run. (b) Chosen: Athena views over silver. The same SQL files run in DuckDB for the tests. Views are created by the state machine, not Terraform.
- Encryption. (a) SSE-S3: no separate key charge (the KMS price is at https://aws.amazon.com/kms/pricing/). (b) Chosen: one customer managed KMS key with rotation; its fixed monthly charge is part of the cost note.
- Bronze CSV catalog tables. They list every column, `memo` included, because the CSV SerDe maps columns by position. The SerDe cannot read embedded newlines in a quoted value, so a `memo` with a newline is read wrongly; bronze is for lineage and silver is the query layer.
- Money stays in integer cents through silver and in the gold views built so far.

## Modules and typed public APIs (src/ledgerpipe/)

`schema.py`, `landing.py`, `manifest.py`, `planting.py`, `checksum.py`, `quality.py`, `transform.py` and `cost.py` are built. Every other module below is planned, not built. The tests of `landing`, `manifest`, `planting` and `checksum` (not the moto and synthbiz tests) run under Python 3.9 with `make glue39`, which does not run the handler tests because the handlers target the Lambda runtime (Python 3.12); `schema` is imported by the landing tests.

- `schema.py`: `TABLES: Mapping[str, TableSpec]`; `@dataclass(frozen=True) class TableSpec(name: str, columns: tuple[Column, ...], primary_key: tuple[str, ...], foreign_keys: Mapping[str, str])`; `def columns(table: str) -> list[str]`.
- `landing.py`: `class LandingError(ValueError)`; `def read_table(stream: TextIO, table: str) -> Iterator[dict[str, str]]` (header must equal the spec; bad UTF-8, `csv.Error`, missing or extra columns, wrong field counts, duplicate header names, a byte order mark and oversize fields raise `LandingError` with the table and line; an unknown table raises on the call; the caller opens the file with `encoding="utf-8", newline=""` and sets size caps).
- `manifest.py`: `@dataclass(frozen=True) class BatchManifest(batch_id: str, files: Mapping[str, str])`; `def parse_manifest(text: str, batch_id: str) -> BatchManifest` (the synthbiz manifest has no batch id, so the caller passes the one from the upload prefix); `def missing_files(m: BatchManifest, present: Mapping[str, str]) -> list[str]` (sorted names that are absent or have a different SHA-256); `ManifestError(ValueError)` for bad JSON, duplicate keys, wrong shape, missing keys or a bad id, file name or digest. Echoed values in messages are cut to 80 characters.
- `planting.py`: `Row = dict[str, str]`; `@dataclass(frozen=True) class Counts(unbalanced: int = 1, orphan_fk: int = 1, duplicate_pk: int = 1, bad_period: int = 1, negative_cents: int = 1)`; `@dataclass(frozen=True) class Planted(unbalanced, orphan_fk, duplicate_pk, bad_period, negative_cents: tuple[str, ...])`; `def plant(tables: Mapping[str, Sequence[Mapping[str, str]]], seed: int, counts: Counts = Counts()) -> tuple[dict[str, list[Row]], Planted]`; `PlantingError(ValueError)`. synthbiz plants no quality errors (a clean batch has none of these problems), so this helper does. It copies the tables and, from a seeded generator, changes distinct rows: adds one cent to the first line of each chosen `je_id` (unbalanced entry), sets `account_id` to `ORPHAN-0` on chosen `journal_lines` rows (orphan foreign key), appends a copy of chosen `customers` rows (duplicate primary key), sets `period` to `2025-13` on other `journal_lines` rows (bad period) and negates `amount_cents` on chosen `ap_invoices` rows (negative cents). On a clean input each check finds exactly the planted count. `Planted` lists the changed ids. Too few candidate rows, a missing table, a negative count or a bad number raises `PlantingError`.
- `checksum.py`: `class ChecksumError(ValueError)`; `def sha256_hex(head: Mapping[str, object]) -> str` (reads the `ChecksumSHA256` of a `head_object` response made with `ChecksumMode="ENABLED"`).
- `quality.py`: `@dataclass(frozen=True) class CheckResult(name: str, table: str, severity: Literal["error", "warn"], failed_rows: int, sample_ids: tuple[str, ...])`; `def run_checks(tables: Mapping[str, Iterable[Mapping[str, str]]]) -> list[CheckResult]`; `def is_blocking(results: Sequence[CheckResult]) -> bool`. Built. The header check lives in `landing.read_table`, which raises `LandingError`, so `run_checks` takes rows that already passed it. Checks and severities (listed in docs/quality.md): `table_present`, `table_not_empty`, `primary_key_not_null`, `primary_key_unique`, `foreign_key_resolves`, `integer_cents_parse`, `period_format` (`YYYY-MM`), `entry_balanced` (debits equal credits per `je_id`) and `subledger_ties_to_entry` are error-level; `amount_not_negative` is error-level for the columns `debit_cents` and `credit_cents` of `journal_lines` and `amount_cents` of `ap_invoices`, `ap_payments`, `ar_invoices` and `ar_receipts` (bank and reconciling amounts may be negative); `duplicate_payment` (same vendor, invoice and amount on an `ap_payments` row that is not the first) is the one warn-level check, because it targets the labeled duplicate payment anomalies that synthbiz writes on purpose (the check command is in docs/quality.md). A default seed 42 batch has no error-level failure and is not blocking, and a test asserts it. A subledger row ties when its `amount_cents` equals the sum of `debit_cents` of its `je_id`. When a planted batch is checked, the tie check fails on each negated invoice and on each subledger row that points at an unbalanced entry, and a test derives that count independently.
- `transform.py`: `class TransformError(ValueError)`; `def cast_row(table: str, row: Mapping[str, str]) -> dict[str, object]`; `def write_parquet(table: str, rows: Iterable[Mapping[str, str]], out_dir: Path, partition_by: str | None = None) -> list[Path]`. Built. `cast_row` turns `integer` columns into Python ints (64 bit range, up to 19 digits) and `date` columns into dates (`YYYY-MM-DD` only); an empty integer or date cell becomes `None`, and an empty text cell stays an empty string. The money columns (`debit_cents`, `credit_cents`, `amount_cents`) and the date columns `posting_date`, `invoice_date`, `due_date`, `payment_date` and `receipt_date` must not be empty, because an empty cell would drop a line from a sum or put an invoice in the wrong aging bucket. A missing or extra column, an empty required cell, a bad value or a cell that is not text raises `TransformError` with the table and column; echoed values are cut to 80 characters. `write_parquet` writes `part-0.parquet` in `out_dir`, or, with `partition_by`, one `<column>=<value>/part-0.parquet` per value, and the partition column is left out of the files, as a Glue partition table expects. The value must match `[A-Za-z0-9._-]{1,64}`, so an empty cell is rejected, and two values that differ only by case raise `TransformError`, because a case-insensitive file system would merge them. `write_parquet` also raises `TransformError` when `out_dir` is a file or already holds any file, so stale partitions never mix with a new batch. It holds all rows in memory, writes a file with no rows for an empty unpartitioned table, and writes no file for an empty partitioned one. Types: `string`, `int64`, `date32`.
- `glue_job.py`: `def main(argv: Sequence[str]) -> int` (thin wrapper: S3 paths in, `transform` calls, exit code).
- `handlers/on_landing.py`, `handlers/quality_gate.py`, `handlers/run_report.py`: each `def handler(event: Mapping[str, Any], context: object)` returning a `TypedDict` result (built), with input shapes as `TypedDict`s; boto3 clients passed in through a small factory so tests inject moto clients.
- `asl.py` (built, with `AslError(ValueError)`): `def load_definition(path: Path, subs: Mapping[str, str], raw: Mapping[str, str] | None = None) -> dict[str, Any]` (`subs` values are escaped as JSON text, `raw` values must be one JSON value each, the text is filled in one pass, and the file is limited to 1 MiB); `def validate(defn: Mapping[str, Any]) -> list[str]`; `def walk(defn: Mapping[str, Any], outcomes: Mapping[str, str]) -> list[str]` (returns the visited state names for a given set of task outcomes: a Task or Map state takes `ok`, `fail` or `fail:<error name>` and follows the first Catch rule that matches, a Choice state takes the name of a target; states inside a Map state are named `Map/State`). `steps.py` (built): `bronze_key`, `silver_prefix`, `gold_files`, `quality_branch`, `fail`, `check_event`, `run_quality_gate` and `run_report_handler`, the functions behind the DAG tasks (the last two check the batch id and the bucket names, then call the handler); `StepError(ValueError)` and `RunFailed(StepError)`. docs/orchestration.md lists the choices where this spec is silent.
- `cost.py` (built): frozen dataclasses `PriceLine` (price, per, minimum, round_to, source URL, region, date read, note), `Prices` (eight lines loaded from `prices.toml` by `load_prices`), `RunUsage(lambda_gb_seconds: Decimal, lambda_requests: int, sfn_transitions: int, glue_dpu_seconds: Decimal, athena_bytes: Sequence[int], s3_puts: int, s3_gets: int)`, `CostItem` and `CostEstimate`; `def estimate(usage: RunUsage, prices: Prices) -> CostEstimate` (itemized, `Decimal`, applies the per-query minimum bytes and the minimum billed Glue duration listed in `prices.toml`, with the KMS key in `fixed_monthly`). Bad files and bad numbers raise `CostError`; display rounding and number limits are in docs/cost.md.

## Algorithm complexity

These bounds are design targets for planned code, not measured.

N landing rows in total, E journal entries, K key values, P periods, I open invoices, S states and T transitions in the ASL. Quality checks: one pass over the rows, O(N) time; memory O(K) for the key and foreign-key sets plus O(E) for entry totals, total across all tables. Manifest completeness: O(files). Transform: O(N) cast and write; partitioning by period is a hash bucket, O(N). ASL validate: O(S + T) reachability by BFS; walk: O(S + path length). Gold views: trial balance is one hash aggregate, O(N); aging joins open invoices to month ends, O(I P). Cost estimate: O(queries).

## Tests

The tests of the landing reader, manifest parser, planting helper, checksum decoder, quality checks, transform, gold views, state machine checks and walks, `steps.py` and the Airflow DAG are built. Every other item in this section is planned, not built.

- moto: S3 (landing, copy, rejected prefix, `ChecksumSHA256` of single part and multipart uploads, built for the checksum cases), Glue catalog (create and get databases and tables, UpdateTable swap), Athena (workgroup create and get, `start_query_execution` call shape only), Step Functions (create and `start_execution`; two tests for a repeated name, one with the same input and one with a different input, see Data flow step 2), EventBridge (rule and target creation only).
- Direct handler calls in pytest with sample S3 EventBridge event JSON and moto clients: complete batch starts one execution; missing file or bad hash starts none and names the file; repeated event starts nothing new.
- Airflow DAG (built, `tests/test_dag.py`): `DagBag` import has no errors (a cycle is an import error), each task has its exact callable, the edge set equals a list in the test, the six ASL walks are chains of DAG edges, the call column of docs/orchestration.md matches the callables, and the templated `op_kwargs` render to the expected values for a sample `dag_run.conf` (rendered with a stand-in task instance, not a running Airflow). apache-airflow, pytest and boto3 are pinned in the dependency group `airflow`, separate from the `dev` extra, so `make setup` and `make all` do not install it; it is installed only by `make airflow-check`, into its own environment, and no server runs. The DAG test is not part of `make all` and does not run in the CI workflow, because it needs a large install and a network download. The test is skipped when Airflow is absent. `dags/` is outside the coverage measure, which covers `src/ledgerpipe`. THIRD_PARTY_NOTICES.md lists the group.
- Data quality naming: each check in `quality.py` is listed in docs/quality.md with its severity and the rows it counts.
- Silver swap: a moto test reads the partition locations after the swap and asserts every one points at the new batch.
- ASL walk (built, `tests/test_asl.py`, with a hypothesis test that every walk of the real file ends in Succeed or Fail): every target state exists, every state is reachable, every Task has a Catch, every path ends in Succeed or Fail, no cycles, Retry and Catch rules are well formed with `States.ALL` last; six walks (pass, quality fail, Glue fail, Athena fail through the Map item processor, a failed reject report and a failed failure report) end in the expected state, and a test points `Next` of `ReportFailed` elsewhere to show that a failure takes its Catch.
- DuckDB proof (built, `tests/test_gold.py`): `sql/gold/*.sql` run in DuckDB over the Parquet from `transform.write_parquet`. Expected values come from an independent pure Python sum over the landing CSV (`tests/gold_expected.py`, two synthbiz batches) and from a hand-derived five-entry fixture written next to the test, with an overpaid invoice, every aging bucket edge and a case with no invoices. Each gold file also parses with sqlglot in the Trino dialect (a parse check only).
- Terraform: `terraform fmt -check`, `terraform validate`, `terraform test` with `mock_provider "aws"` and `command = plan` (assert public access blocks, KMS encryption, versioning, workgroup enforcement, the lifecycle rule filters (none expires a current batch prefix), IAM `statement` input blocks without `*` actions (asserted on the inputs, because the rendered JSON is a mock string under `mock_provider`), EventBridge pattern on `manifest.json`), tflint with the AWS ruleset pinned, checkov with `--skip-download`; every skipped check is listed in `.checkov.yaml` with a reason.
- Property tests (hypothesis): random balanced entries pass; changing one line by one cent fails exactly that `je_id`; duplicated primary keys are counted exactly; `read_table` round-trips any field text (commas, quotes, newlines, non-ASCII) written by `csv.writer` (built); malformed input (bad UTF-8, short rows, wrong header) raises `LandingError` and nothing else (built); `cast_row` then Parquet then read back equals the input, for every table, with and without partitioning (built).
- Planted problems: `planting.plant` is built and tested with hypothesis: for any clean generated tables, any seed and counts from 0 to 3, independent check functions in `tests/ledger_checks.py` find exactly the planted count per check; a hand-derived four-line batch and a real synthbiz batch are also tested. `tests/test_quality.py` asserts the `quality.py` results against the same counts with hypothesis, using those independent functions. The synthbiz labeled anomalies (for example duplicate payments) are a separate test: each error-level check that targets a labeled anomaly type is planned to flag rows, asserted with a row count above zero.
- Regression: golden counts per table for one seed, with hand-derived totals beside them; cost estimate on a fixed `RunUsage` against a hand-computed value.
- Python 3.9: `make glue39` runs `tests/test_landing.py`, `tests/test_manifest.py`, `tests/test_planting.py` and `tests/test_checksum.py` under Python 3.9 with uv (built). The moto checksum tests, the schema test against synthbiz and the real-output tests run on 3.12 only.
- Coverage: pytest runs with `--cov-fail-under=100` for `src/`, so a drop fails `make all`.

## Benchmark (benchmarks/run.py)

Planned, not built.

Inputs: synthbiz seed 42, sizes small, medium and large, 12 and 36 months. Equality is planned to be asserted before any number is reported.
1. Quality checks: streaming stdlib pass versus a pandas baseline that loads every table and runs the same checks. Metrics: median wall time of 5 runs, peak memory (tracemalloc), same results.
2. Bytes scanned (the Athena cost driver): for each gold view, bytes read from CSV (whole files, the baseline) versus Parquet column chunks for the referenced columns, and versus Parquet with a one-period filter on the partitioned table. Bytes come from Parquet metadata; Athena's own accounting may differ.
Output: docs/benchmark.md with the table, machine line and exact commands.

## README numbers

`scripts/reproduce_readme.py` is planned in module step 11, with a test that runs it against a fixture README (one README with right numbers that passes and one with a wrong number that fails). `scripts/reproduce_readme.py --check` prints every number in the README and fails if one differs; it is planned to be wired into `make all` and CI in module step 13, when the README has its numbers. The headline number is planned to be the bytes-scanned ratio of CSV to partitioned Parquet for one gold view on the seed 42 medium dataset. docs/benchmark.md is planned to say the pandas baseline compares time and memory only and is not the AWS cost driver; the bytes table comes first.

## Cost note per run

`run_report` is planned to add an itemized estimate (today it writes the event counts and timings only): Lambda GB-seconds and requests, Step Functions transitions, Glue DPU time with its minimum billed duration, Athena bytes per query with the per-query minimum, S3 requests, plus fixed monthly items (KMS key) shown apart. Prices come from `prices.toml`, one line per price with source URL, region and the date it was read. Output is labeled an estimate. In the local run, usage numbers come from local timings and file sizes, so they are not AWS measurements.

## Demo

`make demo` is planned to run one batch end to end with no account: synthbiz writes a batch, moto S3 holds it, `on_landing` is called directly, `asl.walk` drives local stand-ins for each Task (the same Python functions the Lambdas and Glue job call), DuckDB serves the gold views. Output: a static HTML run report (checks, row counts, gold tables, cost estimate) using the `:root` design token block copied from the synthbiz demo, readable on a phone, keyboard reachable, no external calls, checked with the browser check script at desktop and phone sizes. A second command runs a batch changed by `planting.plant` (built; one unbalanced entry, one orphan foreign key, one duplicate primary key, one bad period and one negative amount, with a fixed seed) and shows the rejected path and the check counts. Every page says "synthetic data".

## CI

One workflow, `ci.yml`, runs ruff, ruff format, mypy strict on `src/`, pytest and `make glue39` on every push to main and every pull request (built); the same checks run locally with `make all`. The workflow also has a terraform job (fmt, validate, test; built). It is planned to run the same commands as `make all` as it grows: pytest with coverage, the DuckDB proof, tflint, checkov, and the benchmark in quick mode (equality only). Tool versions (Terraform, tflint, ruleset, checkov, Python) are planned to be pinned in one file and checked by `make all`. Python setup uses uv.

## Planned module order

1. Scaffold, pins, schema from synthbiz.
2. Landing reader and manifest, with property tests, the planting helper and the checksum decoder (built).
3. Quality checks, with property tests and planted problems (built).
4. Transform to Parquet and the DuckDB gold proof (built).
5. Cost estimate and prices file (built).
6. Handlers with moto (built). The run report holds the event counts and timings; the check results and the cost estimate in it are planned for step 12.
7. ASL file, walker and Airflow DAG (built).
8. Terraform storage, catalog and Athena, with terraform test.
9. Terraform compute, orchestration and IAM, with terraform test.
10. tflint, checkov and the check pins.
11. Benchmark and `scripts/reproduce_readme.py` with its fixture README test.
12. Local demo and run report.
13. Docs, README limits, `reproduce_readme.py --check` in `make all` and CI, and final CI.

## Decisions

See docs/adr.

## Repo layout

Target layout. Only `infra/main.tf`, `infra/modules/storage`, `infra/modules/catalog`, `infra/modules/athena`, `infra/tests/`, `docs/iam.md`, `schema.py`, `landing.py`, `manifest.py`, `planting.py`, `checksum.py`, `quality.py`, `transform.py`, `cost.py`, `asl.py`, `steps.py`, `handlers/`, `sql/gold`, `dags/`, `infra/statemachine/`, `docs/orchestration.md` and their tests exist today.

```
dags/                  ledgerpipe_run.py (Airflow, not deployed)
src/ledgerpipe/        schema, landing, manifest, planting, checksum, quality, transform, glue_job, asl, steps, cost, handlers/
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
- View SQL is proven in DuckDB, whose dialect is close to but not the same as Athena's Trino engine. The sqlglot check parses the syntax only; date and interval typing, and window frame rules, are not checked against Trino. Accounts of one type are assumed to share the normal side, so a contra account would be summed with the wrong sign in the balance sheet. The moto Athena tests are planned to check call shapes only.
- The state machine is checked by the ASL walk and the structure checks, not by running it in moto or on AWS. The Glue job is planned to be checked by direct function calls.
- The four Lambda Retry error names were read on the AWS documentation pages named in docs/orchestration.md (2026-11-25). The Glue and Athena names were not found there and no run confirms them. The DAG tasks `copy_to_bronze`, `transform`, `swap_silver` and `create_views` compute locations only and call no AWS API.
- The moto S3 checksum test cannot show how real S3 marks a composite checksum: moto returns no `ChecksumType` and no `-N` suffix on the checksum for a multipart object, so the test relies on the `-N` suffix of the ETag, and `sha256_hex` also checks the other two signs. Real S3 is not called.
- S3 to EventBridge delivery is not tested; handlers get sample event JSON.
- Terraform mock providers return fake values; a passing plan does not prove apply works or that IAM allows every call at runtime. No IAM policy simulation is done.
- Cost figures are estimates from a dated price file and local usage, not a bill. The prices marked "check source" in `prices.toml` were not confirmed on the page, and the Glue minimum assumes one DPU.
- `cost.py` needs Python 3.12 (the `requires-python` of the project), so it is not part of the Python 3.9 check. `DEFAULT_PRICES_PATH` works from a source checkout only.
- The tests listed above run under Python 3.9 and 3.12 only. The Glue job itself, pyarrow on Python shell 3.9 and the zip in `--extra-py-files` are not run anywhere.
- Lambda size and time limits are planned to be checked only against local batch sizes.

## Data and license

Synthetic data only, from synthbiz at a pinned tag; DATA.md records its license and the check command. All rights reserved by Mehmet Tuzunkan. LICENSE is an exact copy of the project template with the creation year; pyproject uses `license = "LicenseRef-Proprietary"` and `license-files = ["LICENSE"]`. README License section: "All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan". Run reports and sample output carry the same notice. Outside code contributions are not accepted; bug reports by issue are fine. Third-party tools keep their own licenses, listed in THIRD_PARTY_NOTICES.md from installed metadata. Not affiliated with Amazon Web Services.

## Disclaimer

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance. Quality check output is an analysis of synthetic data, not an audit, review or compilation.
