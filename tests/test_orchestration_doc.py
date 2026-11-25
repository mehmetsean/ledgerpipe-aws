import pytest

from asl_helpers import WALKS, outcome_text, real_definition
from orchestration_doc import DOC, cells, mapping, parse_mapping, parse_walks, section

TABLE = """# T

## State to DAG task

| State | DAG task | What the DAG task calls |
| --- | --- | --- |
{rows}
"""


def table(*rows: str) -> str:
    return TABLE.format(rows="\n".join(rows))


def test_every_state_is_in_the_mapping_table_once():
    states = list(real_definition()["States"])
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


def test_walk_table_lists_the_six_walks():
    text = DOC.read_text(encoding="utf-8")
    rows = parse_walks(text)
    assert len(rows) == 6
    assert rows == [
        (case, outcome_text(outcomes), last) for case, (outcomes, last) in WALKS.items()
    ]


def test_good_rows_parse():
    text = table(
        "| `A` | `a_b` | `steps.fail` with status `x` |",
        "| `B` | none | the Pass state |",
    )
    assert parse_mapping(text) == {"A": ("a_b", "steps.fail"), "B": ("", "")}


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("| `A` | `a_b` |", "table row has 2 cells, not 3"),
        ("| `A` | `a_b` | `x` | extra |", "table row has 4 cells, not 3"),
        ("| A | `a_b` | `x.y` |", "bad state cell in row"),
        ("| `A` | a_b | `x.y` |", "bad task cell in row"),
        ("| `A` | `a_b` | text only |", "no call named in row"),
    ],
)
def test_malformed_rows_fail(row: str, message: str):
    with pytest.raises(ValueError, match=message):
        parse_mapping(table(row))


def test_duplicate_state_fails():
    text = table("| `A` | none | x |", "| `A` | none | y |")
    with pytest.raises(ValueError, match="state A is listed twice"):
        parse_mapping(text)


def test_cells_and_section_helpers():
    assert cells("| a | b |", 2) == ["a", "b"]
    assert section(table("| `A` | none | x |"), "State to DAG task") == [
        "| `A` | none | x |"
    ]
