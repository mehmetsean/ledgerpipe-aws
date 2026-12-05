# ledgerpipe-aws

**Problem.** A ledger batch that lands in a data lake can break accounting rules (an entry that
does not balance, a key with no parent, a bad period), and a query over raw CSV reads every byte
of every column.

**What was measured.** Whether the 12 error level quality checks pass a clean batch and flag
planted errors of 5 kinds with exact counts (tests/test_quality.py). The bytes a gold view reads
from CSV and from Parquet, recomputed by `make reproduce` (scripts/reproduce_readme.py).

**Result.** On synthetic data, a clean synthbiz seed 42 batch (small size, 12 months) has no
error level failure, and every planted error is flagged with its exact count. Near and typo
duplicate payments are not caught. For `fct_trial_balance_monthly` (medium size, 12 months), CSV
reads 450716 bytes for all periods and Parquet reads 3536 bytes for one period, 127.5x less. The
[Athena pricing page](https://aws.amazon.com/athena/pricing/) states a 10 MB minimum per query,
which the cost model takes as 10 MiB, so at this size that is a scan ratio, not a cost saving.
Nothing here has run on AWS.

ledgerpipe-aws is a small AWS pipeline for synthetic ledger data: S3, Glue, Athena, Lambda,
EventBridge and Step Functions, described in Terraform, with plain Python for the logic. It
checks the accounting rules of a batch before load, writes Parquet and seven gold views, and
prints a cost estimate per run. It is for data engineers and analytics engineers who want a
tested, least privilege layout for finance data, and for trainers who need a runnable example
with known planted errors. Every check runs on this machine with no AWS account, and nothing
here has run on a real AWS account.

Status: first version, not released. Every step of the build plan in
[docs/spec.md](docs/spec.md) is built. Items that spec marks as planned are not built. Built:

- Python: CSV, manifest and checksum readers, [quality checks](docs/quality.md) with error
  planting, Parquet transform, five Lambda handlers, Glue script, [cost estimate](docs/cost.md).
- AWS files: seven gold views, [state machine and Airflow DAG](docs/orchestration.md), Terraform
  with [IAM notes](docs/iam.md) and [checks](docs/checks.md), and a terraform guard script.
- A local demo with a run report (`make demo`) and a [benchmark](docs/benchmark.md).

![Top of the local run report for a batch of synthetic data](docs/screenshots/run-report.png)

The picture is the top of the report from one `make demo` run on synthetic data. Times differ on
each run.

The state machine file and the DAG file have never run anywhere. The Terraform has never been
applied to an account. The design is in [docs/design.md](docs/design.md) and the architecture
diagram is in the same file.

Not affiliated with Amazon Web Services.

## Quickstart

1. Install: `make setup`
2. Run one batch: `make demo`
3. Open `demo/out/report.html` in a browser.
4. Run a batch with planted errors: `make demo-rejected`
5. Open `demo/out/report-rejected.html`.

Both commands run on this machine with no AWS account. synthbiz writes a small synthetic batch,
moto holds the S3 buckets, and the same Python functions the Lambda functions and the Glue job
call run in the order that a walk of the state machine file gives. DuckDB runs the gold view
files. Step Functions, Lambda, Glue and Athena do not run.

The report is one HTML file with no script and no outside address. It shows the result, every
quality check with its failed row count, the walked states with local timings, row counts per
table, the first rows of each gold view, and a cost estimate from `prices.toml`. The usage
behind the estimate is local (timings and calls to moto S3), not measured on AWS.
The second report shows the planted errors, the rejected path and the check counts. `make demo`
fails when the run does not succeed, and `make demo-rejected` fails when the batch is not
rejected. Details and limits are in the Demo section of [docs/spec.md](docs/spec.md).

## Check the checks

1. Install: `make setup`
2. Run everything: `make all`

Checks run locally with `make all`. The workflow in `.github/workflows/ci.yml` has a test job
and a terraform job, on every push to main and every pull request. The test job runs ruff,
mypy and pytest directly (the same commands as `make lint`, `make types` and `make test`, but
without the banned words file), then `make glue39`, `make bench-quick`, `make reproduce`,
`make demo` and `make demo-rejected`. The terraform job runs `make tf-fmt`, `make tf-validate`,
`make tf-test`, `make tf-guard-check`, `make tf-catalog-check`, `make tflint`, `make checkov`
and `make pins`. `make bench` and `make airflow-check` are not run in CI. The Python 3.9 check
in `make glue39` needs uv, because uv downloads that Python version.
`make all` runs, in order:

- `make lint`: ruff and ruff format.
- `make types`: mypy in strict mode on `src` and `demo`.
- `make test`: pytest with hypothesis property tests, branch coverage and a coverage limit of
  100 percent.
- `make glue39`: the shared module tests under Python 3.9 and a compile check of the shared
  sources. The target downloads Python 3.9 with uv. It does not run the handler tests, because
  the handlers target the Lambda runtime (Python 3.12), not the Python 3.9 of the Glue Python
  shell job type.
- `make tf-fmt`, `make tf-validate`, `make tf-test`, `make tf-guard-check`,
  `make tf-catalog-check`, `make tflint`, `make checkov` and `make pins`. These need the
  terraform command, version 1.7 or newer. `make tflint` and `make checkov` need those two tools
  installed at the versions in `tools.pins`, which `make pins` checks. docs/checks.md lists the
  15 checkov checks that are skipped and why. `make tf-catalog-check` fails when
  `infra/modules/catalog/tables.json` differs from what `scripts/gen_catalog_tables.py` writes.
- `make bench-quick`: runs the streaming quality checks and the pandas baseline on synthbiz seed
  42 data, plain and with planted errors, and fails if the results differ.
- `make reproduce`: fails when a number in the Benchmark section below or a bytes table in
  docs/benchmark.md differs from a recomputed value.
- `make demo` and `make demo-rejected`.

`make bench` records the full benchmark run in docs/benchmark.md. `make airflow-check` is a
separate check, not part of `make all` and not run in the CI workflow: it installs a pinned
Apache Airflow into its own virtual environment (the Makefile variable `AIRFLOW_VENV`), needs
network access, and runs the DAG test of `dags/ledgerpipe_run.py`. Plain `pytest` skips that
test when Airflow is absent. The dev install pulls synthbiz from GitHub, so it needs network
access.

The tests cover the schema, the landing reader, the manifest parser, the planting helper, the
quality checks, the checksum decoder and the handlers (with moto, no AWS account), the transform
from CSV rows to Parquet, the gold view SQL run in DuckDB, the cost estimate, the state machine
file (checked and walked offline), the local demo and its report page, and the license fields.
The gold view tests compare DuckDB results with a pure Python sum over the landing CSV and with
hand-derived values.

`make tf-init`, `make tf-validate` and `make tf-test` start terraform through
`scripts/tf_guard.py`, which stops terraform and its provider processes after a killed run
(up to 5 seconds later, SIGKILL). `make tf-fmt` calls terraform directly. `make tf-guard-check`
kills the guard during a real `terraform test` and checks that no process of the group is left.
POSIX only. The full description and the known limits are in [docs/spec.md](docs/spec.md).

## Benchmark

The numbers are for the gold view `fct_trial_balance_monthly` on synthbiz seed 42, medium size,
12 months. Bytes come from Parquet metadata (compressed column chunks) and may differ from what
Athena reports. The headline ratio mixes three effects: Parquet compression, column pruning and
partition pruning. One period is the last month in the data (the latest period folder of
`journal_lines`). The Athena pricing page states a 10 MB minimum per query, which the cost model
takes as 10 MiB (see [docs/cost.md](docs/cost.md)), so at these sizes the real bill would be that
minimum: the ratio is a scan volume ratio, not a cost ratio. Parquet bytes leave out file footers, so they are a lower bound. Parquet columns means
only the columns the view uses. One period also reads one month of the partitioned
`journal_lines` table. `make reproduce` recomputes every number in this table and the bytes
tables in docs/benchmark.md, and fails if one differs. It does not reproduce the timing table,
which is one recorded run on one machine. That table was recorded before the `date_parse` and
`line_one_sided` checks were added, which add work to both methods. Time and memory against a
pandas baseline are in
[docs/benchmark.md](docs/benchmark.md); tracemalloc may not see every buffer of the pandas C
parser, so the pandas peak could be understated. That baseline compares time and memory only and
is not the AWS cost driver.

| Number | Value |
| --- | --- |
| CSV bytes read by fct_trial_balance_monthly | 450716 |
| Parquet bytes, referenced columns, all periods | 31556 |
| Parquet bytes, referenced columns, one period | 3536 |
| CSV bytes divided by Parquet bytes, all periods | 14.3x |
| CSV bytes divided by Parquet bytes, one period (headline) | 127.5x |

## Usage notes

One test reads a list of banned words from the file named in the environment variable
`LEDGERPIPE_BANNED_WORDS` and skips when it is not set. `make test` sets that variable only when
`DENYLIST=<path>` points to an existing file. Without it, or with a path that does not exist, the
test is skipped and the test output names the skip reason. The CI workflow has no such file, so
it skips the test too.

`make glue39` needs uv and a network download of Python 3.9 the first time.

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the
manifest text (about 1 MB) and the number of rows.

## Limits

- No deploy to a real account is planned.
- The local demo never ran on real AWS. It calls the handler functions and the Glue job script
  in one Python process, with moto for S3, an in-memory stand-in for the Glue catalog and DuckDB
  for the gold views. It does not run Step Functions, so the payload wiring of the state machine
  file is not exercised.
- In the run report, the per-check results and the cost estimate are filled only by the local
  demo. The state machine file passes neither to `run_report`.
- Cost figures are an estimate from a dated price file and local usage, not a bill. Some prices
  in `prices.toml` are marked "not confirmed: check source".
- The Lambda functions have no dead letter queue and no reserved concurrency. The state machine
  and EventBridge retries are the failure path.
- The state machine has no execution logging and no X-Ray tracing.
- A landing file replaced during a run is not caught: no S3 VersionId is passed from the landing
  check to the quality gate or the copy, so each step reads the current version.
- All data is synthetic. See [DATA.md](DATA.md).
- The balance sheet view sums accounts by account type and assumes every account of a type has
  the same normal side, so a contra account would get the wrong sign.
- The gold views are tested in DuckDB, not in Athena. A parse check with sqlglot in the Trino
  dialect covers syntax only.
- Terraform mock providers return fake values, so a passing plan does not show that apply works
  or that IAM allows every call at runtime.
- The full list of limits is in the Honest limits section of [docs/spec.md](docs/spec.md).

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts
keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
