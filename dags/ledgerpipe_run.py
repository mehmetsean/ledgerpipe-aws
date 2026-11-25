from datetime import datetime, timezone
from pathlib import Path

from airflow.providers.standard.operators.python import (
    BranchPythonOperator,
    PythonOperator,
)
from airflow.sdk import DAG

from ledgerpipe import steps

GOLD = Path(__file__).resolve().parent.parent / "sql" / "gold"
CONF = "{{ dag_run.conf['%s'] }}"
IDS = {
    "batch_id": CONF % "batch_id",
    "landing_bucket": CONF % "landing_bucket",
    "report_bucket": CONF % "report_bucket",
}
LOCATIONS = "Computes a location only. Calls no AWS API."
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
        python_callable=steps.run_report_handler,
        trigger_rule=rule,
        op_kwargs={"event": event},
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
        python_callable=steps.run_quality_gate,
        op_kwargs={"event": IDS},
    )
    choice = BranchPythonOperator(
        task_id="quality_choice",
        python_callable=steps.quality_branch,
        op_kwargs={"result": "{{ ti.xcom_pull(task_ids='quality_gate') }}"},
    )
    copy = PythonOperator(
        task_id="copy_to_bronze",
        doc_md=LOCATIONS,
        python_callable=steps.bronze_key,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    transform = PythonOperator(
        task_id="transform",
        doc_md=LOCATIONS,
        python_callable=steps.silver_prefix,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    swap = PythonOperator(
        task_id="swap_silver",
        doc_md=LOCATIONS,
        python_callable=steps.silver_prefix,
        op_kwargs={"table": "journal_lines", "batch_id": IDS["batch_id"]},
    )
    views = PythonOperator(
        task_id="create_views",
        doc_md=LOCATIONS,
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
        trigger_rule="none_skipped",
        python_callable=steps.fail,
        op_kwargs={"reason": "a task failed"},
    )

    gate >> choice
    choice >> copy >> transform >> swap >> views >> done
    choice >> rejected >> stop_rejected
    [gate, choice, copy, transform, swap, views, done, rejected] >> failed
    failed >> stop_failed
