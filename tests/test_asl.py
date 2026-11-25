import copy
import json
import re
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from asl_helpers import TEMPLATE, good, subs
from ledgerpipe import asl
from ledgerpipe.asl import AslError, load_definition, validate, walk


def cut(path: Path) -> str:
    return repr(str(path))[:80]


def real() -> dict[str, Any]:
    return load_definition(TEMPLATE, subs())


def put(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "m.json"
    path.write_text(text, encoding="utf-8")
    return path


def problems(defn: Any) -> list[str]:
    return validate(defn)


PASS = [
    "QualityGate",
    "QualityChoice",
    "CopyToBronze",
    "Transform",
    "SwapSilver",
    "GoldQueries",
    "CreateViews",
    "ReportSucceeded",
    "Succeeded",
]
TO_TRANSFORM = PASS[:4]


def test_real_definition_is_valid():
    assert problems(real()) == []


def test_walk_pass():
    assert walk(real(), {"QualityChoice": "CopyToBronze"}) == PASS


def test_walk_quality_fail():
    got = walk(real(), {})
    assert got == ["QualityGate", "QualityChoice", "ReportRejected", "Rejected"]
    assert real()["States"]["Rejected"]["Type"] == "Fail"


def test_walk_quality_gate_crash():
    got = walk(real(), {"QualityGate": "fail"})
    assert got == ["QualityGate", "ReportFailed", "RunFailed"]


def test_walk_glue_fail():
    outcomes = {"QualityChoice": "CopyToBronze", "Transform": "fail"}
    assert walk(real(), outcomes) == [
        "QualityGate",
        "QualityChoice",
        "CopyToBronze",
        "Transform",
        "ReportFailed",
        "RunFailed",
    ]


def test_walk_athena_fail():
    outcomes = {"QualityChoice": "CopyToBronze", "CreateViews": "fail"}
    assert walk(real(), outcomes) == PASS[:7] + ["ReportFailed", "RunFailed"]


def test_walk_report_fails_after_reject():
    outcomes = {"ReportRejected": "fail"}
    assert walk(real(), outcomes)[-3:] == [
        "ReportRejected",
        "ReportFailed",
        "RunFailed",
    ]


def test_walk_failed_report_ends_in_fail():
    got = walk(real(), {"QualityGate": "fail", "ReportFailed": "fail"})
    assert got == ["QualityGate", "ReportFailed", "RunFailed"]


def test_every_task_has_retry_and_catch_in_real_file():
    count = 0
    todo = [real()]
    while todo:
        scope = todo.pop()
        for state in scope["States"].values():
            if state["Type"] == "Task":
                count += 1
                assert state["Retry"] and state["Catch"]
            if state["Type"] == "Map":
                todo.append(state["ItemProcessor"])
    assert count == 8


def test_state_names_are_pinned():
    assert list(real()["States"]) == [
        "QualityGate",
        "QualityChoice",
        "ReportRejected",
        "Rejected",
        "CopyToBronze",
        "Transform",
        "SwapSilver",
        "GoldQueries",
        "CreateViews",
        "ReportSucceeded",
        "Succeeded",
        "ReportFailed",
        "RunFailed",
    ]


def test_resources_are_pinned():
    states = real()["States"]
    assert states["Transform"]["Resource"] == "arn:aws:states:::glue:startJobRun.sync"
    inner = states["CreateViews"]["ItemProcessor"]["States"]["CreateView"]
    assert inner["Resource"] == "arn:aws:states:::athena:startQueryExecution.sync"
    assert states["CreateViews"]["MaxConcurrency"] == 1
    assert states["CreateViews"]["ItemsPath"] == "$.gold_queries"


def test_gold_queries_are_in_name_order_and_not_empty():
    items = real()["States"]["GoldQueries"]["Result"]
    names = [item["name"] for item in items]
    assert names == [
        "01_dim_account",
        "02_fct_gl_line",
        "03_fct_trial_balance_monthly",
        "04_rpt_income_statement_monthly",
        "05_rpt_balance_sheet_monthly",
        "06_rpt_ar_aging",
        "07_rpt_ap_aging",
    ]
    assert all(item["sql"].startswith("CREATE OR REPLACE VIEW") for item in items)


def test_template_placeholders_equal_the_substitutions():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert set(asl.PLACEHOLDER.findall(text)) == set(subs())


def test_unsubstituted_placeholder_in_load():
    some = subs()
    del some["glue_job_name"]
    del some["athena_workgroup"]
    with pytest.raises(
        AslError,
        match=re.escape(
            "unsubstituted placeholders in definition: "
            "${athena_workgroup}, ${glue_job_name}"
        ),
    ):
        load_definition(TEMPLATE, some)


def test_unsubstituted_placeholder_in_validate():
    defn = good()
    defn["States"]["A"]["Resource"] = "${missing_arn}"
    assert problems(defn) == ["unsubstituted placeholder '${missing_arn}' in state 'A'"]


def test_dollar_paths_are_not_placeholders():
    defn = good()
    defn["States"]["A"]["Parameters"] = {"x.$": "$.a.b", "y": "$$.Execution.Id"}
    assert problems(defn) == []


def test_load_missing_file(tmp_path: Path):
    path = tmp_path / "none.json"
    with pytest.raises(
        AslError, match=re.escape(f"cannot read definition file {cut(path)}")
    ):
        load_definition(path, {})


def test_load_folder(tmp_path: Path):
    with pytest.raises(
        AslError,
        match=re.escape(f"definition file {cut(tmp_path)} is not a regular file"),
    ):
        load_definition(tmp_path, {})


def test_load_symlink(tmp_path: Path):
    target = put(tmp_path, "{}")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(
        AslError,
        match=re.escape(f"definition file {cut(link)} is not a regular file"),
    ):
        load_definition(link, {})


def test_load_too_big(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = put(tmp_path, "{}")
    monkeypatch.setattr(asl, "MAX_BYTES", 1)
    with pytest.raises(
        AslError,
        match=re.escape(f"definition file {cut(path)} is larger than 1 bytes"),
    ):
        load_definition(path, {})


def test_load_at_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = put(tmp_path, "{}   ")
    monkeypatch.setattr(asl, "MAX_BYTES", 5)
    with pytest.raises(AslError, match=re.escape("definition has no 'StartAt' key")):
        load_definition(path, {})


def test_load_not_utf8(tmp_path: Path):
    path = tmp_path / "m.json"
    path.write_bytes(b'{"a": "\xff"}')
    with pytest.raises(
        AslError, match=re.escape(f"definition file {cut(path)} is not UTF-8 text")
    ):
        load_definition(path, {})


def test_load_bad_json(tmp_path: Path):
    with pytest.raises(
        AslError,
        match=re.escape(
            "definition is not valid JSON: Expecting property name enclosed in double"
            " quotes at line 1 column 2"
        ),
    ):
        load_definition(put(tmp_path, "{,}"), {})


def test_load_duplicate_key(tmp_path: Path):
    with pytest.raises(AslError, match=re.escape("definition has a duplicate key 'a'")):
        load_definition(put(tmp_path, '{"a": 1, "a": 2}'), {})


def test_load_deep_nesting(tmp_path: Path):
    text = "[" * 100000 + "]" * 100000
    with pytest.raises(AslError, match=re.escape("definition is nested too deeply")):
        load_definition(put(tmp_path, text), {})


def test_load_not_object(tmp_path: Path):
    with pytest.raises(AslError, match=re.escape("definition must be an object")):
        load_definition(put(tmp_path, "[1]"), {})


@pytest.mark.parametrize("key", ["StartAt", "States"])
def test_load_missing_key(tmp_path: Path, key: str):
    data = {"StartAt": "A", "States": {}}
    del data[key]
    with pytest.raises(AslError, match=re.escape(f"definition has no '{key}' key")):
        load_definition(put(tmp_path, json.dumps(data)), {})


def test_load_bad_substitution_name(tmp_path: Path):
    with pytest.raises(
        AslError, match=re.escape("substitution name 'a b' is not a valid name")
    ):
        load_definition(put(tmp_path, "{}"), {"a b": "x"})


def test_load_bad_substitution_value(tmp_path: Path):
    bad: Any = {"a": 1}
    with pytest.raises(AslError, match=re.escape("substitution 'a' must be text")):
        load_definition(put(tmp_path, "{}"), bad)


def test_load_substitutes_text(tmp_path: Path):
    path = put(tmp_path, '{"StartAt": "${a}", "States": {}}')
    assert load_definition(path, {"a": "X"})["StartAt"] == "X"


def test_load_long_value_is_cut(tmp_path: Path):
    with pytest.raises(AslError) as info:
        load_definition(put(tmp_path, "{}"), {"x" * 200: "v"})
    assert len(str(info.value)) < 130


@given(st.text(max_size=200))
def test_load_never_raises_other_errors(text: str):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "m.json"
        path.write_text(text, encoding="utf-8", errors="replace")
        try:
            load_definition(path, {})
        except AslError:
            pass


def test_validate_not_object():
    assert problems([1]) == ["definition must be an object"]


@pytest.mark.parametrize("states", [None, {}, [1]])
def test_validate_states_shape(states: Any):
    assert problems({"StartAt": "A", "States": states}) == [
        "States must be a non-empty object"
    ]


def test_validate_start_missing():
    defn = good()
    defn["StartAt"] = "Z"
    assert problems(defn) == ["StartAt 'Z' is not a state"]


def test_validate_state_not_object():
    defn = good()
    defn["States"]["S"] = 5
    assert problems(defn) == ["state 'S' must be an object"]


def test_validate_bad_type():
    defn = good()
    defn["States"]["S"] = {"Type": "Wait"}
    assert problems(defn) == ["state 'S' has unsupported Type 'Wait'"]


def test_validate_missing_next_target():
    defn = good()
    defn["States"]["A"]["Next"] = "Z"
    assert problems(defn) == [
        "state 'A' Next 'Z' is not a state",
        "state 'S' is not reachable",
    ]


def test_validate_missing_catch_target():
    defn = good()
    defn["States"]["A"]["Catch"][0]["Next"] = "Z"
    assert problems(defn) == [
        "state 'A' Catch[0] Next 'Z' is not a state",
        "state 'F' is not reachable",
    ]


def test_validate_catch_without_next():
    defn = good()
    del defn["States"]["A"]["Catch"][0]["Next"]
    assert problems(defn) == [
        "state 'A' Catch[0] Next None is not a state",
        "state 'F' is not reachable",
    ]


def test_validate_catch_rule_not_object():
    defn = good()
    defn["States"]["A"]["Catch"] = [5]
    assert problems(defn) == [
        "state 'A' Catch[0] must be an object",
        "state 'F' is not reachable",
    ]


def test_validate_no_next():
    defn = good()
    del defn["States"]["A"]["Next"]
    assert problems(defn) == [
        "state 'A' has no Next",
        "state 'S' is not reachable",
    ]


def test_validate_end_not_allowed():
    defn = good()
    del defn["States"]["A"]["Next"]
    defn["States"]["A"]["End"] = True
    assert problems(defn) == [
        "state 'A' uses End, which is not allowed: "
        "every path must reach Succeed or Fail",
        "state 'S' is not reachable",
    ]


def test_validate_no_catch():
    defn = good()
    del defn["States"]["A"]["Catch"]
    assert problems(defn) == ["state 'A' has no Catch", "state 'F' is not reachable"]


def test_validate_empty_catch():
    defn = good()
    defn["States"]["A"]["Catch"] = []
    assert "state 'A' has no Catch" in problems(defn)


def test_validate_no_retry():
    defn = good()
    del defn["States"]["A"]["Retry"]
    assert problems(defn) == ["state 'A' has no Retry"]


def test_validate_unreachable():
    defn = good()
    defn["States"]["Lost"] = {"Type": "Succeed"}
    assert problems(defn) == ["state 'Lost' is not reachable"]


def test_validate_cycle():
    defn = good()
    defn["States"]["B"] = {"Type": "Pass", "Next": "A"}
    defn["States"]["A"]["Next"] = "B"
    assert problems(defn) == [
        "state 'S' is not reachable",
        "cycle through state 'A'",
    ]


def test_validate_retry_is_not_an_edge():
    defn = good()
    defn["States"]["A"]["Retry"] = [{"ErrorEquals": ["States.ALL"], "Next": "A"}]
    assert problems(defn) == []


def test_validate_catch_back_edge_is_a_cycle():
    defn = good()
    defn["States"]["A"]["Catch"][0]["Next"] = "A"
    assert problems(defn) == ["state 'F' is not reachable", "cycle through state 'A'"]


def test_validate_choice_shape():
    defn = good()
    defn["States"]["C"] = {"Type": "Choice"}
    defn["States"]["A"]["Next"] = "C"
    assert problems(defn) == [
        "state 'C' has no Choices list",
        "state 'S' is not reachable",
    ]


def test_validate_choice_targets():
    defn = good()
    defn["States"]["C"] = {"Type": "Choice", "Choices": [{"Next": "Z"}], "Default": "Y"}
    defn["States"]["A"]["Next"] = "C"
    assert problems(defn) == [
        "state 'C' Choices[0] Next 'Z' is not a state",
        "state 'C' Default 'Y' is not a state",
        "state 'S' is not reachable",
    ]


def test_validate_choice_rule_not_object():
    defn = good()
    defn["States"]["C"] = {"Type": "Choice", "Choices": [3], "Default": "S"}
    defn["States"]["A"]["Next"] = "C"
    assert problems(defn) == ["state 'C' Choices[0] must be an object"]


def test_validate_map_without_processor():
    defn = good()
    defn["States"]["M"] = {
        "Type": "Map",
        "Retry": [],
        "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "F"}],
        "Next": "S",
    }
    defn["States"]["A"]["Next"] = "M"
    assert problems(defn) == ["state 'M' has no ItemProcessor"]


def test_validate_map_needs_catch_but_not_retry():
    defn = good()
    defn["States"]["M"] = {
        "Type": "Map",
        "ItemProcessor": good(),
        "Next": "S",
    }
    defn["States"]["A"]["Next"] = "M"
    assert problems(defn) == ["state 'M' has no Catch"]


def test_validate_inner_scope_problems_carry_the_path():
    inner = good()
    del inner["States"]["A"]["Catch"]
    defn = good()
    defn["States"]["M"] = {
        "Type": "Map",
        "ItemProcessor": inner,
        "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "F"}],
        "Next": "S",
    }
    defn["States"]["A"]["Next"] = "M"
    assert problems(defn) == [
        "state 'M/A' has no Catch",
        "state 'M/F' is not reachable",
    ]


def test_validate_inner_not_object():
    defn = good()
    defn["States"]["M"] = {
        "Type": "Map",
        "ItemProcessor": 4,
        "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "F"}],
        "Next": "S",
    }
    defn["States"]["A"]["Next"] = "M"
    assert problems(defn) == ["M/definition must be an object"]


def test_validate_long_names_are_cut():
    defn = good()
    defn["States"]["A"]["Next"] = "z" * 200
    assert len(problems(defn)[0]) < 130


def test_walk_catch_path():
    assert walk(good(), {"A": "fail"}) == ["A", "F"]
    assert walk(good(), {"A": "ok"}) == ["A", "S"]
    assert walk(good(), {}) == ["A", "S"]


def test_walk_invalid_definition():
    defn = good()
    defn["StartAt"] = "Z"
    with pytest.raises(
        AslError, match=re.escape("definition is invalid: StartAt 'Z' is not a state")
    ):
        walk(defn, {})


def test_walk_unknown_outcome_state():
    with pytest.raises(AslError, match=re.escape("outcomes name an unknown state 'Q'")):
        walk(good(), {"Q": "ok"})


def test_walk_outcome_not_text():
    bad: Any = {"A": 3}
    with pytest.raises(AslError, match=re.escape("outcome for state 'A' must be text")):
        walk(good(), bad)


def test_walk_bad_task_outcome():
    with pytest.raises(
        AslError, match=re.escape("outcome 'no' for state 'A' must be 'ok' or 'fail'")
    ):
        walk(good(), {"A": "no"})


def test_walk_choice_outcome_not_a_target():
    with pytest.raises(
        AslError,
        match=re.escape(
            "outcome 'Transform' for Choice 'QualityChoice' is not one of its targets"
        ),
    ):
        walk(real(), {"QualityChoice": "Transform"})


def test_walk_outcome_for_end_state():
    with pytest.raises(
        AslError, match=re.escape("state 'S' of type Succeed takes no outcome")
    ):
        walk(good(), {"S": "ok"})


def test_walk_choice_without_default_needs_outcome():
    defn = good()
    defn["States"]["C"] = {"Type": "Choice", "Choices": [{"Next": "S"}]}
    defn["States"]["A"]["Next"] = "C"
    with pytest.raises(
        AslError, match=re.escape("Choice 'C' needs an outcome: no Default")
    ):
        walk(defn, {})
    assert walk(defn, {"C": "S"}) == ["A", "C", "S"]


def test_walk_pass_state_steps():
    defn = good()
    defn["States"]["P"] = {"Type": "Pass", "Next": "S"}
    defn["States"]["A"]["Next"] = "P"
    assert walk(defn, {}) == ["A", "P", "S"]


@st.composite
def outcome_sets(draw: st.DrawFn) -> dict[str, str]:
    states = real()["States"]
    out: dict[str, str] = {}
    for name, state in states.items():
        if state["Type"] in ("Task", "Map") and draw(st.booleans()):
            out[name] = draw(st.sampled_from(["ok", "fail"]))
    if draw(st.booleans()):
        out["QualityChoice"] = draw(st.sampled_from(["CopyToBronze", "ReportRejected"]))
    return out


@given(outcome_sets())
def test_every_walk_ends_in_succeed_or_fail(outcomes: dict[str, str]):
    defn = real()
    got = walk(defn, outcomes)
    assert defn["States"][got[-1]]["Type"] in ("Succeed", "Fail")
    assert got[0] == defn["StartAt"]
    assert len(got) == len(set(got))
    assert got[-1] in ("Succeeded", "Rejected", "RunFailed")


@given(outcome_sets())
def test_walk_follows_each_edge(outcomes: dict[str, str]):
    defn = real()
    got = walk(defn, outcomes)
    for here, there in zip(got, got[1:], strict=False):
        state = defn["States"][here]
        if state["Type"] == "Choice":
            allowed = {"CopyToBronze", "ReportRejected"}
        else:
            allowed = {state["Next"]}
            if "Catch" in state:
                allowed.add(state["Catch"][0]["Next"])
        assert there in allowed


def json_values() -> st.SearchStrategy[Any]:
    return st.recursive(
        st.none() | st.booleans() | st.integers() | st.text(max_size=8),
        lambda kids: (
            st.lists(kids, max_size=3)
            | st.dictionaries(
                st.sampled_from(
                    [
                        "Type",
                        "Next",
                        "Catch",
                        "Retry",
                        "States",
                        "StartAt",
                        "Choices",
                        "Default",
                        "End",
                        "ItemProcessor",
                    ]
                ),
                kids,
                max_size=5,
            )
        ),
        max_leaves=20,
    )


@given(json_values())
def test_validate_never_raises(value: Any):
    assert isinstance(validate(value), list)


@given(
    st.dictionaries(
        st.sampled_from(["A", "B", "C", "S", "F"]),
        st.fixed_dictionaries(
            {
                "Type": st.sampled_from(
                    ["Task", "Pass", "Succeed", "Fail", "Choice", "Map"]
                ),
                "Next": st.sampled_from(["A", "B", "C", "S", "F", "Z"]),
                "Default": st.sampled_from(["A", "S"]),
                "Choices": st.just([{"Next": "S"}]),
                "Retry": st.just([{"ErrorEquals": ["States.ALL"]}]),
                "Catch": st.just([{"ErrorEquals": ["States.ALL"], "Next": "F"}]),
                "ItemProcessor": st.just(good()),
            }
        ),
        min_size=1,
    ),
    st.sampled_from(["A", "B", "Z"]),
)
def test_valid_random_graphs_always_walk_to_an_end(states: dict[str, Any], start: str):
    defn = {"StartAt": start, "States": copy.deepcopy(states)}
    if validate(defn):
        return
    got = walk(defn, {})
    assert defn["States"][got[-1]]["Type"] in ("Succeed", "Fail")
