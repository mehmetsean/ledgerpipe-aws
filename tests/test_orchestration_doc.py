from asl_helpers import TEMPLATE, subs
from ledgerpipe.asl import load_definition
from orchestration_doc import DOC, mapping


def test_every_state_is_in_the_mapping_table_once():
    states = list(load_definition(TEMPLATE, subs())["States"])
    found = mapping()
    assert list(found) == states
    text = DOC.read_text(encoding="utf-8")
    for name in states:
        assert text.count(f"\n| `{name}` |") == 1


def test_only_two_states_have_no_task():
    found = [state for state, task in mapping().items() if not task]
    assert found == ["GoldQueries", "Succeeded"]


def test_end_states_map_to_the_stop_tasks():
    found = mapping()
    assert found["Rejected"] == "batch_rejected"
    assert found["RunFailed"] == "run_failed"
    assert found["ReportSucceeded"] == "report_succeeded"
