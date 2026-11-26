# Design

Status: first version, not released. Every step of the build plan is built and none of it has run on a real AWS account. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is one example that can be checked without an AWS account.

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
- `infra/`: exists today. Four buckets, one key, ten bronze and ten silver Glue tables, the `ledgerpipe` workgroup, five Lambda functions, the Glue job, the EventBridge rule, the state machine and seven IAM roles, described in Terraform and checked with `terraform test` and mock providers. Never applied to an account. See [iam.md](iam.md) and the section on compute below.
- `ledgerpipe.glue_job`: exists today. `main(argv)` reads `--batch_id`, `--landing_bucket` and `--report_bucket` (it also reads `--LAKE_BUCKET` as a fallback and ignores other Glue arguments; argument names are not abbreviated; the lake bucket must come from the variable `LAKE_BUCKET` or from `--LAKE_BUCKET`, and `--report_bucket` must equal it exactly, as in the handlers), converts every bronze CSV of the batch with `landing.read_table` and `transform.write_parquet` (`journal_lines` split by `period`) into a temporary folder, and uploads the files to `silver/<table>/batch_id=<id>/` only after every table converted. On a bad table it prints only the table and line or the table and column, such as `journal_lines.debit_cents`, never a cell value. It returns 0, 1 for a bad table, a bad batch id or an AWS error, and 2 for a missing argument. Tested on Python 3.12 against moto S3; `make glue39` only compiles it under Python 3.9. The silver and bronze key formats are written again in the script, because `steps.py` imports the handlers, which target Python 3.12; a test compares them with `steps.silver_prefix`. Disk and memory grow with the batch size (not measured).
- `ledgerpipe.asl`: exists today. `load_definition` reads the template with its placeholders filled, `validate` lists structural problems and `walk` returns the states visited for a set of task outcomes. Bad files and bad shapes raise `AslError`. See [orchestration.md](orchestration.md).
- `ledgerpipe.steps`: exists today. Small functions the Airflow DAG calls for the steps that have no Python function yet: bronze and silver locations, the gold file list, the branch after the quality gate and a failing stop task.
- `demo/`: exists today. `run_local.py` is the command behind `make demo` and `make demo-rejected`, `flow.py` runs one batch through local stand-ins in the order `asl.walk` gives, `catalog.py` is the in-memory stand-in for the Glue catalog, and `report.py` renders the static page. It is outside the package, so it is not in the Lambda zip, and it is under ruff, mypy strict and the coverage limit. See the Demo section of [spec.md](spec.md).
- `ledgerpipe.cost`: exists today. Itemized cost estimate from a dated price file `prices.toml`, in `Decimal`. It applies the Athena per-query minimum and the Glue minimum billed duration (only when the Glue seconds are above zero), and shows the KMS key apart as a fixed monthly item. Output is labeled an estimate. See [cost.md](cost.md).
- `ledgerpipe.handlers`: exist today, tested with moto only, never run on real AWS. Each module has `handler(event, context)` with `TypedDict` shapes, and `handlers.clients.get_client` returns a boto3 client (tests put moto clients in `OVERRIDES`).
  - `on_landing` reads the manifest of a `batches/<batch_id>/manifest.json` event, calls HEAD on each listed file, turns `ChecksumSHA256` into hex with `checksum.sha256_hex` and compares with `manifest.missing_files`. A missing file, a wrong hash or a missing or multipart checksum is named in `problems` and nothing starts. Otherwise it starts the execution `batch-<batch_id>-<first 12 hex of the manifest sha256>`. It describes that execution first and returns `duplicate` if it exists (a closed execution with the same name counts too, tested after `stop_execution`), and it also treats `ExecutionAlreadyExists` as `duplicate`. Two events at the same moment can both pass the describe step, and then Step Functions decides. AWS documents the behavior of a repeated start (see spec.md, Data flow step 2), but only moto was tested here. Reads at most 1 MB of manifest.
  - `quality_gate` lists the batch prefix, streams each table CSV through `landing.read_table` into `quality.run_checks` and writes `runs/<batch_id>/quality.json` to the report bucket. When an error-level check fails, or a table cannot be read (`error` holds the reason, cut to 200 characters, and the counts show `blocking` 1 with no checks), it copies the batch to `rejected/<batch_id>/` in the landing bucket and returns `passed` false. Rows are read as a stream; memory grows with the distinct keys, as in `quality`. Keys under `rejected/<batch_id>/` that are not in the batch are deleted, so a rerun leaves no stale file. `copy_object` handles objects up to 5 GB; larger files would need a multipart copy, which is not built. Batch size was not tested beyond the small synthbiz batches.
  - `copy_to_bronze` takes the `CopyToBronze` payload (`batch_id`, `landing_bucket`, `report_bucket`, the last one being the lake bucket). It first calls HEAD on `batches/<batch_id>/<table>.csv` for all ten tables, so a missing file raises `HandlerError` before anything is copied. Then it copies each file to `steps.bronze_key(table, batch_id)` in the lake bucket and returns the keys. The manifest is not copied. A rerun overwrites the same keys, so it gives the same state. A failure in the middle of the copies leaves the files copied so far; bronze is read only after `Transform` starts, and a retry copies all ten again. It does not check the file contents again, as `quality_gate` did that. `copy_object` handles objects up to 5 GB; a larger file would need a multipart copy, which is not built, and the handler fails with the AWS error. A rerun of the same `batch_id` with different file content overwrites the bronze files of that batch, so bronze is one prefix per batch id and not immutable against a re-landed batch with the same id.
  - `swap_silver` takes the `SwapSilver` payload. For each of the ten silver tables it first lists `silver/<table>/batch_id=<id>/` in the lake bucket (`steps.silver_prefix`) and refuses an empty prefix, and for `journal_lines` a prefix with no `period=<value>/` folder. Then it reads every Glue table (database `ledger_silver`), and every `journal_lines` partition, and checks that each old location is under `s3://<lake>/silver/<table>/`, so a table location edited to point at another table, folder or bucket stops the run before any write. Only then it writes. An unpartitioned table gets `UpdateTable` with the new location (the table input keeps the name, description, owner, retention, storage descriptor, partition keys, type and parameters). For `journal_lines` it calls `BatchCreatePartition` for periods in the new batch that have no partition and `BatchUpdatePartition` for the others, at most 100 entries per call. A partition whose period is not in the new batch is not changed and its objects are not tagged, so its data stays readable and is not expired; a batch is therefore a snapshot only for the periods it holds. After each table is swapped it calls `PutObjectTagging` with `superseded=true` on every object under each old location, one call per object. An old location that is a parent of the new prefix (the first batch, where the table points at `silver/<table>/`) or inside it is not tagged. It returns the batch id, the old locations by table (the run report is planned to record them) and the number of objects tagged. A rerun of the same batch changes nothing. If a run fails after some tables were swapped, a retry swaps the rest, and the tables already swapped keep their tags. If `UpdateTable` succeeded and the tagging call then failed, a retry does not tag that table's old objects, because the table already points at the new batch: those objects stay untagged and the lifecycle rule does not expire them. Tagging before the swap was rejected, because a failed swap would then leave live data tagged for expiry. `PutObjectTagging` replaces the whole tag set of an object, and no other tag is used in this project, so nothing is lost; a bucket with other tags would need a read and merge, which is not built. The swap is not atomic, as in the load pattern decision of spec.md. A batch with many objects can reach the 300 second state timeout, because tagging is one call per object; this was not measured.
  - `run_report` checks the event (status, counts, ISO times with a zone, finish not before start) and writes `runs/<batch_id>/report.json`. The check counts in the report are the ones passed in the event. When the event has a `checks` list (at most 1000 items; each item has exactly `name`, `table`, `severity`, `failed_rows` and `sample_ids`, with text of at most 200 characters and at most 20 sample ids), the report holds it, and its length must equal `counts.checks`. When the event has a `usage` object (the seven `cost.RunUsage` fields, the two decimal ones as plain digit text), the report holds the estimate from `cost.estimate` and `prices.toml` under `cost`. Without them both fields are null. The state machine file passes neither, and `prices.toml` is not in the Lambda zip, so only the local demo fills them. `counts` may be left out or null only when `status` is `failed`; the report then holds `"counts": null`. Times may end in `Z`. The handlers need Python 3.12 or newer on Lambda, because `datetime.fromisoformat` accepts `Z` from 3.11 and the tests run on 3.12.
  - Bad events raise `HandlerError` and nothing else. An AWS error other than a missing object becomes a `HandlerError` that names the operation and the error code only, with no ARN or account id. Lambda environment: `STATE_MACHINE_ARN` and `LAKE_BUCKET` for `on_landing`. `on_landing`, `quality_gate`, `copy_to_bronze`, `swap_silver` and `run_report` fail closed: when `LANDING_BUCKET` or `LAKE_BUCKET` (the one each handler checks) is not set, the handler raises `HandlerError`, and the bucket names in an event must equal them. `quality_gate`, `copy_to_bronze` and `swap_silver` also refuse an event whose landing bucket and report bucket are the same. The S3 `ExpectedBucketOwner` parameter is not used, because no account id is available in the repo. The buckets checked are: `on_landing`, the landing bucket; `quality_gate`, `copy_to_bronze` and `swap_silver`, both; `run_report`, the report bucket. The IAM policy must still limit access to the project buckets.
  - `make glue39` does not run the handler tests, because the handlers target the Lambda runtime (Python 3.12) and not the Glue Python 3.9 shell.
  - `handlers.clients.OVERRIDES` is a test hook and is never set in handler code. boto3 is provided by the Lambda Python runtime and is not packaged.
  - IAM needs: `states:StartExecution` and `states:DescribeExecution`; `s3:GetObject` (HEAD included, with `ChecksumMode`) on `batches/*` and `s3:ListBucket` on `batches/*` for `on_landing` and `quality_gate`; `s3:PutObject` on `runs/*` in the report bucket; `s3:PutObject` and `s3:DeleteObject` on `rejected/*`, `s3:ListBucket` on `rejected/*` and `s3:GetObject` on `batches/*` as the copy source for `quality_gate`. `copy_to_bronze` needs `s3:GetObject` on `batches/*` (HEAD and the copy source) and `s3:PutObject` on `bronze/*`. `swap_silver` needs `s3:ListBucket` on `silver/*`, `s3:PutObjectTagging` on `silver/*`, `glue:GetTable`, `glue:UpdateTable`, `glue:GetPartitions`, `glue:BatchCreatePartition` and `glue:BatchUpdatePartition` on the silver tables. The roles are built; see [iam.md](iam.md) for the exact lists.

## Architecture

```mermaid
flowchart LR
  subgraph landing_zone[Landing]
    L[landing bucket: batch CSV files and manifest.json]
  end
  EB[EventBridge rule on the manifest object]
  OL[on_landing]
  subgraph sm[Step Functions ledgerpipe-run]
    QualityGate[QualityGate]
    QualityChoice{QualityChoice}
    ReportRejected[ReportRejected]
    Rejected([Rejected])
    CopyToBronze[CopyToBronze]
    Transform[Transform]
    SwapSilver[SwapSilver]
    GoldQueries[GoldQueries]
    CreateViews[CreateViews]
    ReportSucceeded[ReportSucceeded]
    Succeeded([Succeeded])
    ReportFailed[ReportFailed]
    RunFailed([RunFailed])
  end
  subgraph lake_zone[Lake bucket and Glue catalog]
    BR[bronze: CSV copy]
    SI[silver: Parquet]
    GO[gold views in Athena]
    RP[runs/batch_id: quality.json and report.json]
  end
  L --> EB --> OL
  OL --> QualityGate
  QualityGate --> QualityChoice
  QualityChoice -- clean --> CopyToBronze
  QualityChoice -- error-level failure, Default --> ReportRejected
  ReportRejected --> Rejected
  CopyToBronze --> Transform
  Transform --> SwapSilver
  SwapSilver --> GoldQueries
  GoldQueries --> CreateViews
  CreateViews --> ReportSucceeded
  ReportSucceeded --> Succeeded
  ReportFailed --> RunFailed
  QualityGate -. Catch .-> ReportFailed
  ReportRejected -. Catch .-> ReportFailed
  CopyToBronze -. Catch .-> ReportFailed
  Transform -. Catch .-> ReportFailed
  SwapSilver -. Catch .-> ReportFailed
  CreateViews -. Catch .-> ReportFailed
  ReportSucceeded -. Catch .-> ReportFailed
  ReportFailed -. Catch .-> RunFailed
  CopyToBronze --> BR
  Transform -- Glue job glue_job.py --> SI
  SwapSilver --> SI
  CreateViews --> GO
  QualityGate --> RP
  ReportRejected --> RP
  ReportSucceeded --> RP
  ReportFailed --> RP
```

Layers: landing holds the CSV files as synthbiz wrote them, bronze is a copy of those files, silver is typed Parquet written by the Glue job, and gold is seven Athena views over silver. The handlers are `on_landing` (trigger), `quality_gate`, `copy_to_bronze`, `swap_silver` and `run_report`; `Transform` is the Glue job and `CreateViews` runs the files in `sql/gold` as Athena queries. A failure of a state ends in `ReportFailed` and then the `RunFailed` state, and a rejected batch ends in `ReportRejected` and then the `Rejected` state. The state names come from `infra/statemachine/ledgerpipe-run.asl.json.tftpl`; `tests/test_orchestration_doc.py` checks the state list in [orchestration.md](orchestration.md) against that file, and `tests/test_design_diagram.py` checks that this diagram draws every state of that file and every edge between states. A line in the state subgraph, or a line that names a state, that the test cannot read fails the test. Edges to the bucket and catalog nodes and the edge labels are not checked.

## Gold SQL

Problem: the gold views are meant for Athena, which cannot run in this repo. Options: (a) run the SQL in DuckDB, which executes it over the same Parquet files; (b) transpile with sqlglot and compare text, which proves nothing about results. Chosen: (a) for results and sqlglot with the Trino dialect as a syntax check only. To stay close to both engines the files use `CAST`, `date_diff('day', ...)`, `INTERVAL '1' MONTH`, window sums and `CASE`, with no engine specific functions. Costs: the dialects still differ, so a DuckDB pass is not a Trino pass.

The trial balance groups journal lines by account and period; aging joins every invoice dated on or before each month end and filters open ones, cost months x invoices. Gold views use an inner join to the chart of accounts, so a line with an unknown account is left out; the quality gate runs the quality checks before any load, and the error-level check `foreign_key_resolves` flags such a line. Check: `.venv/bin/pytest --no-cov tests/test_gold.py tests/test_transform.py tests/test_quality.py`.

## Caller duties

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).

## Storage, catalog and Athena (Terraform)

Problem: the buckets, the key, the catalog and the workgroup must be described so a reader can check their settings without an account. Options: (a) one flat root module, simple but hard to test in parts; (b) one module per concern (`storage`, `catalog`, `athena`) tested on its own with `terraform test`. Chosen: (b).

- Buckets: `landing`, `lake`, `athena-results`, `access-logs`, named `<bucket_prefix>-<role>`. Each has a public access block, versioning, a TLS-only policy that also denies TLS versions below 1.2, `BucketOwnerEnforced` object ownership (ACLs off) and a lifecycle configuration. `landing`, `lake` and `athena-results` use SSE-KMS with one customer managed key that rotates. `access-logs` uses SSE-S3, because the AWS documentation says the destination bucket of server access logging must use SSE-S3, read 2026-11-25 (https://docs.aws.amazon.com/AmazonS3/latest/userguide/enable-server-access-logging.html). `landing`, `lake` and `athena-results` write their access logs to `access-logs`.
- Lifecycle: noncurrent versions are removed after 30 days. In `lake`, objects tagged `superseded=true` expire 7 days after creation. Query results under `results/` expire after 30 days and logs under `logs/` after 90 days. No rule on `landing` or `lake` expires a current object by prefix or by age alone; a test checks every rule.
- Catalog: `ledger_bronze`, `ledger_silver` and `ledger_gold`. The column lists come from `infra/modules/catalog/tables.json`, which `scripts/gen_catalog_tables.py` writes from `ledgerpipe.schema`. `tests/test_terraform_schema.py` compares the file with `schema.columns()` and with hand-written lists for `journal_lines`. Bronze tables read CSV with the Hive OpenCSVSerde (a third-party AWS component), so every bronze column is a string. The SerDe maps columns by position, so each bronze table lists every schema column in the order of the landed CSV, `memo` included. The SerDe cannot read an embedded newline inside a quoted `memo` value, so a row with one is read wrongly. Silver is the query layer, and bronze is for lineage only. A bronze table points at `bronze/<table>/` in the lake bucket. Each batch lands under it as `bronze/<table>/batch_id=<id>/<table>.csv` (`steps.bronze_key`), the same place as `lake/bronze/<table>/batch_id=<id>/` in the spec. Glue does not treat `batch_id=<id>` as a partition here, and Athena is expected to read the files below the table location (not checked against an account), so a bronze table is meant to show every batch and has no `batch_id` column. Silver tables point at `silver/<table>/` and the load step is planned to move the location to the newest batch. `journal_lines` in silver is partitioned by `period`, and the column is not repeated in the file.
- Athena: workgroup `ledgerpipe` with enforced settings, results in `results/` of the results bucket encrypted with the key, and a scan cutoff per query of 1073741824 bytes by default. The cutoff is a limit, not a budget.
- Check: `make tf-fmt tf-validate tf-test`. The tests use `mock_provider "aws"` with `command = plan`. A mock provider returns fake values, so a passing plan does not show that `apply` works.

## Compute, orchestration and IAM (Terraform)

Problem: the functions, the job, the rule and the state machine need roles, and the roles need the ARNs of the functions and the state machine, so a role that points at a resource that points at the role is a cycle. Options: (a) one module with every resource and the ARNs read from the resources, which gives a cycle between the state machine role and the functions unless the policies are split into attachments; (b) separate `iam`, `compute` and `orchestration` modules, where the `iam` module builds every ARN from the names, the account, the region and the partition. Chosen: (b), with the names defined once in `infra/main.tf`.

- `modules/iam`: seven roles (five functions, the Glue job, the state machine), each with an `access` policy; the five functions and the Glue job also have a `logs` policy. Details and wildcards in [iam.md](iam.md).
- `modules/compute`: one zip of the `*.py` files under `src/ledgerpipe` made with `archive_file` (no `__pycache__`, no other file types), five `python3.12` functions with the handler `ledgerpipe.handlers.<name>.handler`, one log group per function, and the Glue job `ledgerpipe-transform` (`pythonshell`, Python 3.9, Glue 3.0, capacity 0.0625, 60 minutes, one run at a time). The script `glue_job.py` and the zip are uploaded to `code/` in the lake bucket with the key of the storage module. Every function gets `LANDING_BUCKET` and `LAKE_BUCKET`; `on_landing` also gets `STATE_MACHINE_ARN`, which the handler reads. Function timeouts are below the 300 seconds of their state. The functions have `depends_on` on the log groups so a group exists with its retention before the first call. `terraform test` cannot assert `depends_on`; it checks that every function has a log group of its own name.
- The Terraform has no setting for environment variables on a Glue job. `LAKE_BUCKET` is a default job argument, `--LAKE_BUCKET`, and `glue_job.py` takes the variable when it is set and the argument otherwise. The check of `--report_bucket` against it stays. On the `--LAKE_BUCKET` path the check compares two values from the same `StartJobRun` call, so it is weaker there: the default argument can be overridden by anyone who may call `glue:StartJobRun`. Whether Glue also passes job arguments as environment variables was not checked.
- `modules/orchestration`: the state machine from the template, with the function ARNs, the job name, the workgroup name and the gold queries (`jsonencode` of the `sql/gold` files in name order); the EventBridge rule with the pattern `source aws.s3`, `detail-type Object Created`, the landing bucket and the key `batches/*/manifest.json` (the `wildcard` operator); the target `on_landing` with up to three retries within an hour; and the permission that lets only that rule invoke the function. The bucket notification to EventBridge is in the storage module.
- Python code paths in the zip: the Lambda runtime provides boto3, and `quality_gate` and the others import only the standard library and `ledgerpipe`. The zip also holds `transform.py`, which needs pyarrow and is used only by the Glue job.
- Check: `make tf-fmt tf-validate tf-test`. `infra/tests/compute.tftest.hcl`, `orchestration.tftest.hcl` and `iam.tftest.hcl` pin the functions, the environment, the job arguments, the rule pattern, the definition and the action lists. Mock providers do not check that AWS accepts a value. The `wildcard` operator of the rule pattern and the Python shell job settings were not tried on AWS.
