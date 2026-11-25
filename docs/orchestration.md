# Orchestration

The state machine is `infra/statemachine/ledgerpipe-run.asl.json.tftpl`. The Airflow DAG is `dags/ledgerpipe_run.py`. The DAG is not deployed and no Airflow server runs. Neither file has run on a real AWS account. The Terraform that deploys the state machine is `infra/modules/orchestration/main.tf`; it has never been applied.

## State to DAG task

Every top-level state of the state machine, in file order. The test `tests/test_orchestration_doc.py` reads this table, fails on a malformed row, and checks that it lists each state once, in the file order. `tests/test_dag.py` checks the task column and the first call in the last column against the DAG.

| State | DAG task | What the DAG task calls |
| --- | --- | --- |
| `QualityGate` | `quality_gate` | `steps.run_quality_gate`, which checks the batch id and the bucket names and then calls `handlers.quality_gate.handler` |
| `QualityChoice` | `quality_choice` | `steps.quality_branch` |
| `ReportRejected` | `report_rejected` | `steps.run_report_handler` with status `rejected` |
| `Rejected` | `batch_rejected` | `steps.fail` |
| `CopyToBronze` | `copy_to_bronze` | `steps.bronze_key` |
| `Transform` | `transform` | `steps.silver_prefix` |
| `SwapSilver` | `swap_silver` | `steps.silver_prefix` |
| `GoldQueries` | none | the Pass state only holds the view SQL; the DAG reads the files in `create_views` |
| `CreateViews` | `create_views` | `steps.gold_files` |
| `ReportSucceeded` | `report_succeeded` | `steps.run_report_handler` with status `succeeded` |
| `Succeeded` | none | the end of the DAG after `report_succeeded` |
| `ReportFailed` | `report_failed` | `steps.run_report_handler` with status `failed` |
| `RunFailed` | `run_failed` | `steps.fail` |

The DAG tasks `copy_to_bronze`, `transform`, `swap_silver` and `create_views` only compute the locations and file names that the real step uses, and their `doc_md` says so. They call no AWS API. The handlers for the copy and the swap, and the Glue job script, are built as Python code, and the Terraform that deploys them is in `infra/modules/compute`. The DAG is a map of the flow that can be checked offline, not a second implementation of it. The other tasks call helpers in `src/ledgerpipe`; the real work is in the handlers.

The two report tasks and the gate task check the batch id (`[a-z0-9-]{1,40}`) and each bucket name (3 to 63 characters of `a-z`, `0-9` and `-`, no dash at either end) before the handler is called. A bad value from `dag_run.conf` stops the task with a `StepError`. The DAG renders templates as native objects, so a batch id of only digits arrives as a number and the check refuses it with "must be text". The handlers accept such an id. This is a known limit of the DAG.

If `report_failed` itself fails, `run_failed` still runs, as `RunFailed` follows the Catch of `ReportFailed` in the state machine. The DAG gives `run_failed` the trigger rule `none_skipped`, so it runs after `report_failed` succeeds or fails and is skipped when `report_failed` is skipped.

## Choices where the spec is silent

- Reject path. `quality_gate` already writes the check report and copies the batch to `rejected/<batch_id>/`, so the state machine has one state for the run report (`ReportRejected`) and then a `Fail` state, not a separate copy state.
- `QualityChoice` sends the run on when `$.quality.passed` is true. Every other value goes to the reject path, through its `Default`.
- Failure path. Every Task state and the Map state has a Catch on `States.ALL` that goes to `ReportFailed`, which writes a report with status `failed` and no counts, then `RunFailed`. If `ReportFailed` itself fails, the run goes straight to `RunFailed`. `QualityChoice` (a Choice state) and `GoldQueries` (a Pass state) have no Catch: the AWS error handling page says catchers are available for Task, Parallel and Map states (https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html, read 2026-11-25). `QualityChoice` has a `Default`, so no input ends without a matching rule. A `States.Runtime` error is not caught by `States.ALL` (same page), so a bad path in a state can still end the run without a report. The state machine is not changed for that.
- Run report times come from the Step Functions context object: `$$.Execution.StartTime` and `$$.State.EnteredTime`.
- Retry. The four Lambda service errors `Lambda.ServiceException`, `Lambda.AWSLambdaException`, `Lambda.SdkClientException` and `Lambda.TooManyRequestsException` are retried three times by every Lambda task. The first three are listed on https://docs.aws.amazon.com/step-functions/latest/dg/sfn-best-practices.html and `Lambda.TooManyRequestsException` on the error handling page above, both read 2026-11-25. The Glue task retries only `Glue.ConcurrentRunsExceededException`. The Athena task retries `Athena.TooManyRequestsException`. The Glue and Athena error names are not on the pages read and were not checked against a real run. Retries are not part of a walk. The `CreateViews` Map state has no Retry of its own: the Athena task inside it retries on its own.
- Timeouts: 300 seconds for Lambda and Athena tasks, 3600 seconds for the Glue job.
- `CreateViews` is a Map state with `MaxConcurrency` 1. Its items come from the Pass state `GoldQueries`. The placeholder `${gold_queries}` stands for a JSON list of `{"name", "sql"}` objects, one per file in `sql/gold`, in name order. The loader in `asl.py` puts the text in before it reads the JSON, and `templatefile` with `jsonencode` does the same in `infra/modules/orchestration`; `infra/tests/orchestration.tftest.hcl` checks the filled definition. A Map state cannot send an inner failure to a state outside it, so the inner task ends in a `Fail` state and the Map state has its own Catch.
- The Lambda handlers `copy_to_bronze` and `swap_silver` are built (see design.md). Their ARNs are placeholders in the template; the Terraform fills them with the ARNs of the deployed functions.

## Loader

`asl.load_definition(path, subs, raw)` reads the template and fills the placeholders in one pass over the text, so a value that contains `${other}` is never filled again.

- `subs` holds text values. Each one is escaped as JSON text, so a quote, a backslash or a line break stays inside its string and cannot add a key.
- `raw` holds JSON values, such as `gold_queries`. Each one must parse as exactly one JSON value, and it is put in as it is.
- A name in both groups, a name that the template does not use, a placeholder with no value and the Terraform escape `$${` are all errors. The escape is refused, not translated.
- The file is opened once without following links and read up to 1 MiB plus one byte. A link, a folder or a pipe is refused. The filled text is also limited to 1 MiB, the Step Functions limit for a definition (https://docs.aws.amazon.com/step-functions/latest/dg/service-quotas.html, read 2026-11-25).

## ASL walk

`asl.walk(defn, outcomes)` returns the visited states. A state inside a Map state is named with the Map name and a slash, for example `CreateViews/CreateView`, in the result and in the outcomes. A Task or Map state takes the outcome `ok` (default), `fail` or `fail:<error name>`. A `fail` is the error `States.TaskFailed`. The walk follows the first Catch rule that matches the error name: a rule matches a name it lists, `States.ALL` matches any name except `States.Runtime` and `States.DataLimitExceeded`, and `States.TaskFailed` matches any name except `States.Timeout`. An error that no rule matches is an `AslError`. A Map state with outcome `ok` walks its item processor once; if that ends in a `Fail` state, the `Error` of that state is the error the Map Catch sees. A Choice state takes the name of a target state as its outcome, or its Default when none is given. The tests walk six paths:

| Case | Outcomes | Last state |
| --- | --- | --- |
| Pass | `QualityChoice=CopyToBronze` | `Succeeded` |
| Quality fail | none | `Rejected` |
| Glue fail | `QualityChoice=CopyToBronze`, `Transform=fail` | `RunFailed` |
| Athena fail | `QualityChoice=CopyToBronze`, `CreateViews/CreateView=fail` | `RunFailed` |
| Reject report fails | `ReportRejected=fail` | `RunFailed` |
| Failure report fails | `QualityGate=fail`, `ReportFailed=fail` | `RunFailed` |

The Athena fail walk is `CreateViews`, `CreateViews/CreateView`, `CreateViews/ViewFailed`, `ReportFailed`, `RunFailed`, after the states before the Map. Another test points the `Next` of `ReportFailed` at `Succeeded`, to show that a failure takes the Catch and not `Next`.

`asl.validate` returns a list of problems: a target that does not exist, a state that cannot be reached, a Task or Map without a Catch, a Task without a Retry or a Resource, a Retry or Catch rule without a non-empty `ErrorEquals` list, a Retry rule with a bad `IntervalSeconds`, `MaxAttempts` or `BackoffRate`, `States.ALL` that is not alone or not in the last rule, a Fail state whose `Error` or `Cause` is not text, a state name longer than 80 characters, `End` (every path must end in `Succeed` or `Fail`), a cycle (Retry is not an edge), and a `${name}` placeholder left in the text.

## DAG tests

`make airflow-check` installs the pinned `apache-airflow` into a separate virtual environment (the Makefile variable `AIRFLOW_VENV`, default `.venv-airflow`) and runs `tests/test_dag.py`. It checks that `DagBag` loads the file with no import errors, that each task has its exact callable, that the set of edges equals a list written in the test, that the walks of the state machine are chains of DAG edges, that the call column of the table above matches the callables, that the trigger rules of the failure tasks are as described above, and that the templates in `op_kwargs` render to the expected values for a sample `dag_run.conf`. A cycle shows up as an import error of `DagBag`. The render test uses a stand-in for the task instance, not a running Airflow.

The DAG test is not part of `make all` and does not run in the CI workflow, because it needs a large install of Airflow and a network download. Without Airflow, `pytest` skips this file. `dags/` is outside the coverage measure, which covers `src/ledgerpipe` only.

Limits: the DAG tasks are not run, the template placeholders are filled by the loader in the tests and not by Terraform, and the tests under `tests/` are not type checked: `mypy --strict` runs on `src` only, and the helper files in `tests/` carry annotations where that was cheap.
