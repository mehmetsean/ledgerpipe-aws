import os
import tempfile
from typing import Any

import pytest

from asl_helpers import ROOT, TEMPLATE, subs
from ledgerpipe.asl import load_definition, walk
from orchestration_doc import mapping

pytest.importorskip("airflow", reason="run make airflow-check to install it")

TASKS = {
    "quality_gate",
    "quality_choice",
    "copy_to_bronze",
    "transform",
    "swap_silver",
    "create_views",
    "report_succeeded",
    "report_rejected",
    "batch_rejected",
    "report_failed",
    "run_failed",
}


def bag() -> Any:
    scratch = os.environ.get("TZ_SCRATCH")
    home = tempfile.mkdtemp(dir=f"{scratch}/tmp" if scratch else None)
    os.environ["AIRFLOW_HOME"] = home
    os.environ["AIRFLOW__CORE__LOAD_EXAMPLES"] = "False"
    from airflow.dag_processing.dagbag import DagBag

    return DagBag(dag_folder=str(ROOT / "dags"), safe_mode=False)


def order(dag: Any) -> list[str]:
    return [task.task_id for task in dag.topological_sort()]


def test_dagbag_has_no_import_errors():
    found = bag()
    assert found.import_errors == {}
    assert list(found.dags) == ["ledgerpipe_run"]


def test_task_ids_are_pinned():
    dag = bag().dags["ledgerpipe_run"]
    assert set(dag.task_ids) == TASKS


def test_graph_has_no_cycle():
    dag = bag().dags["ledgerpipe_run"]
    assert len(order(dag)) == len(TASKS)
    seen: set[str] = set()
    for task_id in order(dag):
        task = dag.get_task(task_id)
        assert task.upstream_task_ids <= seen
        seen.add(task_id)


def test_each_task_calls_a_function_from_src():
    dag = bag().dags["ledgerpipe_run"]
    for task_id in dag.task_ids:
        call = dag.get_task(task_id).python_callable
        assert call.__module__.startswith("ledgerpipe."), task_id


def dag_path(names: list[str]) -> list[str]:
    ids = {state: task for state, task in mapping().items() if task}
    return [ids[name] for name in names if name in ids]


def edges(dag: Any) -> set[tuple[str, str]]:
    return {
        (task_id, child)
        for task_id in dag.task_ids
        for child in dag.get_task(task_id).downstream_task_ids
    }


def test_each_asl_walk_is_a_chain_of_dag_edges():
    dag = bag().dags["ledgerpipe_run"]
    defn = load_definition(TEMPLATE, subs())
    walks = [
        walk(defn, {"QualityChoice": "CopyToBronze"}),
        walk(defn, {}),
        walk(defn, {"QualityChoice": "CopyToBronze", "Transform": "fail"}),
    ]
    found = edges(dag)
    for names in walks:
        path = dag_path(names)
        assert len(path) >= 3
        for pair in zip(path, path[1:], strict=False):
            assert pair in found, pair


def test_pass_path_order_matches_the_state_machine():
    dag = bag().dags["ledgerpipe_run"]
    defn = load_definition(TEMPLATE, subs())
    path = dag_path(walk(defn, {"QualityChoice": "CopyToBronze"}))
    assert path == [
        "quality_gate",
        "quality_choice",
        "copy_to_bronze",
        "transform",
        "swap_silver",
        "create_views",
        "report_succeeded",
    ]
    ranks = [order(dag).index(task) for task in path]
    assert ranks == sorted(ranks)


def test_failure_report_follows_every_other_task():
    dag = bag().dags["ledgerpipe_run"]
    failed = dag.get_task("report_failed")
    others = TASKS - {"report_failed", "run_failed", "batch_rejected"}
    assert failed.upstream_task_ids == others
    assert failed.trigger_rule.value == "one_failed"


def test_mapping_task_column_matches_the_dag():
    dag = bag().dags["ledgerpipe_run"]
    assert {t for t in mapping().values() if t} == set(dag.task_ids)
