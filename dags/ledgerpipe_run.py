from datetime import datetime, timezone
from pathlib import Path

from airflow.providers.standard.operators.python import (
    BranchPythonOperator,
    PythonOperator,
)
from airflow.sdk import DAG

from ledgerpipe import steps
from ledgerpipe.handlers import quality_gate, run_report

GOLD = Path(__file__).resolve().parent.parent / "sql" / "gold"
CONF = "{{ dag_run.conf['%s'] }}"
IDS = {
    "batch_id": CONF % "batch_id",
    "landing_bucket": CONF % "landing_bucket",
    "report_bucket": CONF % "report_bucket",
}
QUALITY_COUNTS = "{{ ti.xcom_pull(task_ids='quality_gate')['counts'] }}"


def report(
    task_id: str, status: str, counts: str | None, rule: str = "all_success"
) -> PythonOperator:
    event = {
        "batch_id": IDS["batch_id"],
        "status": status,
        "report_bucket": IDS["report_bucket"],
        "started_at": "{{ dag_run.start_date.isoformat() }}",
        "finished_at": "{{ ti.start_date.isoformat() }}",
        "counts": counts,
    }
    return PythonOperator(
        task_id=task_id,
        python_callable=run_report.handler,
        trigger_rule=rule,
        op_kwargs={"event": event, "context": None},
    )


with DAG(
    dag_id="ledgerpipe_run",
    schedule=None,
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    render_template_as_native_obj=True,
) as dag:
    gate = PythonOperator(
        task_id="quality_gate",
        python_callable=quality_gate.handler,
        op_kwargs={"event": IDS, "context": None},
    )
    choice = BranchPythonOperator(
        task_id="quality_choice",
        python_callable=steps.quality_branch,
        op_kwargs={"result": "{{ ti.xcom_pull(task_ids='quality_gate') }}"},
    )
    copy = PythonOperator(
        task_id="copy_to_bronze",
        python_callable=steps.bronze_key,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    transform = PythonOperator(
        task_id="transform",
        python_callable=steps.silver_prefix,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    swap = PythonOperator(
        task_id="swap_silver",
        python_callable=steps.silver_prefix,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    views = PythonOperator(
        task_id="create_views",
        python_callable=steps.gold_files,
        op_kwargs={"sql_dir": GOLD},
    )
    done = report("report_succeeded", "succeeded", QUALITY_COUNTS)
    rejected = report("report_rejected", "rejected", QUALITY_COUNTS)
    stop_rejected = PythonOperator(
        task_id="batch_rejected",
        python_callable=steps.fail,
        op_kwargs={"reason": "an error-level quality check failed"},
    )
    failed = report("report_failed", "failed", None, "one_failed")
    stop_failed = PythonOperator(
        task_id="run_failed",
        python_callable=steps.fail,
        op_kwargs={"reason": "a task failed"},
    )

    gate >> choice
    choice >> copy >> transform >> swap >> views >> done
    choice >> rejected >> stop_rejected
    [gate, choice, copy, transform, swap, views, done, rejected] >> failed
    failed >> stop_failed
