# Orchestration

The state machine is `infra/statemachine/ledgerpipe-run.asl.json.tftpl`. The Airflow DAG is `dags/ledgerpipe_run.py`. The DAG is not deployed and no Airflow server runs. Neither file has run on a real AWS account.

## State to DAG task

Every top-level state of the state machine, in file order. The test `tests/test_orchestration_doc.py` reads this table and checks that it lists each state once, in the file order. `tests/test_dag.py` checks the task column against the DAG.

| State | DAG task | What the DAG task calls |
| --- | --- | --- |
| `QualityGate` | `quality_gate` | `handlers.quality_gate.handler` |
| `QualityChoice` | `quality_choice` | `steps.quality_branch` |
| `ReportRejected` | `report_rejected` | `handlers.run_report.handler` with status `rejected` |
| `Rejected` | `batch_rejected` | `steps.fail` |
| `CopyToBronze` | `copy_to_bronze` | `steps.bronze_key` |
| `Transform` | `transform` | `steps.silver_prefix` |
| `SwapSilver` | `swap_silver` | `steps.silver_prefix` |
| `GoldQueries` | none | the Pass state only holds the view SQL; the DAG reads the files in `create_views` |
| `CreateViews` | `create_views` | `steps.gold_files` |
| `ReportSucceeded` | `report_succeeded` | `handlers.run_report.handler` with status `succeeded` |
| `Succeeded` | none | the end of the DAG after `report_succeeded` |
| `ReportFailed` | `report_failed` | `handlers.run_report.handler` with status `failed` |
| `RunFailed` | `run_failed` | `steps.fail` |

The DAG tasks `copy_to_bronze`, `transform`, `swap_silver` and `create_views` only compute the locations and file names that the real step uses. They call no AWS API. The Lambda functions for the copy and the swap, and the Glue job, are planned in later steps. The DAG is a map of the flow that can be checked offline, not a second implementation of it.

## Choices where the spec is silent

- Reject path. `quality_gate` already writes the check report and copies the batch to `rejected/<batch_id>/`, so the state machine has one state for the run report (`ReportRejected`) and then a `Fail` state, not a separate copy state.
- `QualityChoice` sends the run on when `$.quality.passed` is true. Every other value goes to the reject path.
- Failure path. Every Task and the Map state catch `States.ALL` and go to `ReportFailed`, which writes a report with status `failed` and no counts, then `RunFailed`. If `ReportFailed` itself fails, the run goes straight to `RunFailed`.
- Run report times come from the Step Functions context object: `$$.Execution.StartTime` and `$$.State.EnteredTime`.
- Retry. Lambda tasks retry the four Lambda service errors three times. The Glue task retries only `Glue.ConcurrentRunsExceededException`, because a second run of the job on the same batch would find files in the output folder. The Athena task retries `Athena.TooManyRequestsException`. These error names are written from memory and were not checked against a real run. Retries are not part of a walk.
- Timeouts: 300 seconds for Lambda and Athena tasks, 3600 seconds for the Glue job.
- `CreateViews` is a Map state with `MaxConcurrency` 1. Its items come from the Pass state `GoldQueries`. The placeholder `${gold_queries}` stands for a JSON list of `{"name", "sql"}` objects, one per file in `sql/gold`, in name order. The loader in `asl.py` puts the text in before it reads the JSON, as the Terraform template does. A Map state cannot send an inner failure to a state outside it, so the inner task ends in a `Fail` state and the Map state has its own Catch.
- The Lambda functions `copy_to_bronze` and `swap_silver` are planned. Their ARNs are placeholders in the template.

## ASL walk

`asl.walk(defn, outcomes)` returns the visited states. A Task or Map state takes the outcome `ok` (default) or `fail`; `fail` follows the first Catch. A Choice state takes the name of a target state as its outcome, or its Default when none is given. The tests walk four paths:

| Case | Outcomes | Last state |
| --- | --- | --- |
| Pass | `QualityChoice` to `CopyToBronze` | `Succeeded` |
| Quality fail | none | `Rejected` |
| Glue fail | `Transform` is `fail` | `RunFailed` |
| Athena fail | `CreateViews` is `fail` | `RunFailed` |

`asl.validate` returns a list of problems: a target that does not exist, a state that cannot be reached, a Task or Map without a Catch, a Task without a Retry, `End` (every path must end in `Succeed` or `Fail`), a cycle (Retry is not an edge), and a `${name}` placeholder left in the text.

## DAG tests

`make airflow-check` installs the pinned `apache-airflow` into a separate environment under `$TZ_SCRATCH` and runs `tests/test_dag.py`. It checks that `DagBag` loads the file with no import errors, that the graph has no cycle, that the task order matches the state machine walks, and that every task calls a function from `src/ledgerpipe`. Without Airflow, `pytest` skips this file. `dags/` is outside the coverage measure, which covers `src/ledgerpipe` only.

Limits: the DAG tasks are not run, the template placeholders are filled by the loader in the tests and not by Terraform, and the DAG renders templates with `render_template_as_native_obj`, which no test executes.
