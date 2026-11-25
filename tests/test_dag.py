import os
import tempfile
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from asl_helpers import ROOT, WALKS, real_definition
from ledgerpipe import steps
from ledgerpipe.asl import walk
from ledgerpipe.handlers.run_report import ReportEvent
from orchestration_doc import calls, mapping

pytest.importorskip("airflow", reason="run make airflow-check to install it")

CALLABLES: dict[str, Callable[..., Any]] = {
    "quality_gate": steps.run_quality_gate,
    "quality_choice": steps.quality_branch,
    "copy_to_bronze": steps.bronze_key,
    "transform": steps.silver_prefix,
    "swap_silver": steps.silver_prefix,
    "create_views": steps.gold_files,
    "report_succeeded": steps.run_report_handler,
    "report_rejected": steps.run_report_handler,
    "batch_rejected": steps.fail,
    "report_failed": steps.run_report_handler,
    "run_failed": steps.fail,
}
TASKS = set(CALLABLES)
CHECKED = ("copy_to_bronze", "transform", "swap_silver", "create_views")
AFTER_GATE = [
    "quality_choice",
    "copy_to_bronze",
    "transform",
    "swap_silver",
    "create_views",
    "report_succeeded",
    "report_rejected",
]
EDGES = {
    ("quality_gate", "quality_choice"),
    ("quality_choice", "copy_to_bronze"),
    ("copy_to_bronze", "transform"),
    ("transform", "swap_silver"),
    ("swap_silver", "create_views"),
    ("create_views", "report_succeeded"),
    ("quality_choice", "report_rejected"),
    ("report_rejected", "batch_rejected"),
    ("report_failed", "run_failed"),
} | {(task, "report_failed") for task in ["quality_gate", *AFTER_GATE]}
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
COUNTS = {"checks": 3, "blocking": 0, "warnings": 1}


@pytest.fixture(scope="module")
def dag() -> Iterator[Any]:
    names = ("AIRFLOW_HOME", "AIRFLOW__CORE__LOAD_EXAMPLES")
    keep = {name: os.environ.get(name) for name in names}
    with tempfile.TemporaryDirectory(prefix="airflow-home-") as home:
        os.environ["AIRFLOW_HOME"] = home
        os.environ["AIRFLOW__CORE__LOAD_EXAMPLES"] = "False"
        from airflow.dag_processing.dagbag import DagBag

        found = DagBag(dag_folder=str(ROOT / "dags"), safe_mode=False)
        assert found.import_errors == {}
        assert list(found.dags) == ["ledgerpipe_run"]
        yield found.dags["ledgerpipe_run"]
    for name, value in keep.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def edges(dag: Any) -> set[tuple[str, str]]:
    return {
        (task_id, child)
        for task_id in dag.task_ids
        for child in dag.get_task(task_id).downstream_task_ids
    }


def dag_path(names: list[str]) -> list[str]:
    ids = {state: task for state, task in mapping().items() if task}
    return [ids[name] for name in names if name in ids]


def render(dag: Any, task_id: str, conf: dict[str, str]) -> dict[str, Any]:
    task = dag.get_task(task_id)
    context = {
        "dag_run": SimpleNamespace(conf=conf, start_date=NOW),
        "ti": SimpleNamespace(
            xcom_pull=lambda task_ids: {"passed": True, "counts": COUNTS},
            start_date=NOW,
        ),
    }
    rendered: dict[str, Any] = task.render_template(task.op_kwargs, context)
    return rendered


CONF = {"batch_id": "b-1", "landing_bucket": "in-bkt", "report_bucket": "out-bkt"}


def test_task_ids_are_pinned(dag: Any):
    assert set(dag.task_ids) == TASKS


def test_each_task_calls_its_pinned_function(dag: Any):
    for task_id, call in CALLABLES.items():
        assert dag.get_task(task_id).python_callable is call, task_id


def test_edges_are_pinned(dag: Any):
    assert edges(dag) == EDGES
    assert len(EDGES) == 17


def test_location_tasks_say_they_compute_locations_only(dag: Any):
    for task_id in CHECKED:
        text = dag.get_task(task_id).doc_md
        assert text == "Computes a location only. Calls no AWS API.", task_id


def test_each_asl_walk_is_a_chain_of_dag_edges(dag: Any):
    defn = real_definition()
    found = edges(dag)
    for case, (outcomes, last) in WALKS.items():
        names = walk(defn, outcomes)
        assert names[-1] == last, case
        path = dag_path(names)
        assert len(path) >= 3, case
        for pair in zip(path, path[1:], strict=False):
            assert pair in found, (case, pair)


def test_pass_path_order_matches_the_state_machine(dag: Any):
    path = dag_path(walk(real_definition(), WALKS["Pass"][0]))
    assert path == [
        "quality_gate",
        "quality_choice",
        "copy_to_bronze",
        "transform",
        "swap_silver",
        "create_views",
        "report_succeeded",
    ]


def test_failure_report_follows_every_other_task(dag: Any):
    failed = dag.get_task("report_failed")
    others = TASKS - {"report_failed", "run_failed", "batch_rejected"}
    assert failed.upstream_task_ids == others
    assert failed.trigger_rule.value == "one_failed"


def test_failed_reject_report_reaches_the_failure_report(dag: Any):
    rejected = dag.get_task("report_rejected")
    assert "report_failed" in rejected.downstream_task_ids
    assert rejected.downstream_task_ids == {"batch_rejected", "report_failed"}
    assert dag.get_task("batch_rejected").trigger_rule.value == "all_success"
    assert dag.get_task("batch_rejected").upstream_task_ids == {"report_rejected"}


def test_failed_failure_report_still_ends_in_run_failed(dag: Any):
    stop = dag.get_task("run_failed")
    assert stop.upstream_task_ids == {"report_failed"}
    assert stop.trigger_rule.value == "none_skipped"


def test_doc_call_column_matches_the_dag(dag: Any):
    found = calls()
    assert set(found) == TASKS
    for task_id, call in CALLABLES.items():
        module = call.__module__.removeprefix("ledgerpipe.")
        assert found[task_id] == f"{module}.{call.__name__}", task_id


def test_mapping_task_column_matches_the_dag(dag: Any):
    assert {t for t in mapping().values() if t} == set(dag.task_ids)


def test_templates_render_for_the_gate_and_choice(dag: Any):
    assert render(dag, "quality_gate", CONF) == {"event": CONF}
    got = render(dag, "quality_choice", CONF)
    assert got == {"result": {"passed": True, "counts": COUNTS}}
    assert render(dag, "copy_to_bronze", CONF) == {
        "table": "journal_lines",
        "batch_id": "b-1",
    }


@pytest.mark.parametrize(
    ("task_id", "status", "counts"),
    [
        ("report_succeeded", "succeeded", COUNTS),
        ("report_rejected", "rejected", COUNTS),
        ("report_failed", "failed", None),
    ],
)
def test_report_templates_render(dag: Any, task_id: str, status: str, counts: Any):
    event = render(dag, task_id, CONF)["event"]
    assert event == {
        "batch_id": "b-1",
        "status": status,
        "report_bucket": "out-bkt",
        "started_at": "2026-01-02T03:04:05+00:00",
        "finished_at": "2026-01-02T03:04:05+00:00",
        "counts": counts,
    }
    assert set(event) == set(ReportEvent.__required_keys__)
    steps.check_event(event, ("report_bucket",))


def test_digits_only_batch_id_renders_as_a_number_and_is_refused(dag: Any):
    event = render(dag, "quality_gate", {**CONF, "batch_id": "2026"})["event"]
    assert event["batch_id"] == 2026
    with pytest.raises(steps.StepError, match="value 2026 must be text"):
        steps.check_event(event, ("landing_bucket",))
