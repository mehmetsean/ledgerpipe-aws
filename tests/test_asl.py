import copy
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, get_args, get_type_hints

import pytest
from hypothesis import event, given
from hypothesis import strategies as st

from asl_helpers import TEMPLATE, good, raw, real_definition, subs
from ledgerpipe import asl
from ledgerpipe.asl import AslError, load_definition, validate, walk
from ledgerpipe.handlers.quality_gate import QualityEvent, QualityResult
from ledgerpipe.handlers.run_report import ReportEvent, ReportResult


def cut(path: Path) -> str:
    return repr(str(path))[:80]


def real() -> dict[str, Any]:
    return real_definition()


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
    "CreateViews/CreateView",
    "CreateViews/ViewCreated",
    "ReportSucceeded",
    "Succeeded",
]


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
    outcomes = {"QualityChoice": "CopyToBronze", "CreateViews/CreateView": "fail"}
    assert walk(real(), outcomes) == [
        "QualityGate",
        "QualityChoice",
        "CopyToBronze",
        "Transform",
        "SwapSilver",
        "GoldQueries",
        "CreateViews",
        "CreateViews/CreateView",
        "CreateViews/ViewFailed",
        "ReportFailed",
        "RunFailed",
    ]


def test_walk_map_level_failure_skips_the_inner_states():
    outcomes = {"QualityChoice": "CopyToBronze", "CreateViews": "fail"}
    assert walk(real(), outcomes)[-3:] == ["CreateViews", "ReportFailed", "RunFailed"]


def test_walk_report_fails_after_reject():
    outcomes = {"ReportRejected": "fail"}
    assert walk(real(), outcomes) == [
        "QualityGate",
        "QualityChoice",
        "ReportRejected",
        "ReportFailed",
        "RunFailed",
    ]


def test_walk_report_fails_after_success():
    outcomes = {"QualityChoice": "CopyToBronze", "ReportSucceeded": "fail"}
    assert walk(real(), outcomes)[-4:] == [
        "CreateViews/ViewCreated",
        "ReportSucceeded",
        "ReportFailed",
        "RunFailed",
    ]


def test_walk_failed_report_takes_its_catch():
    defn = real()
    defn["States"]["ReportFailed"]["Next"] = "Succeeded"
    assert walk(defn, {"QualityGate": "fail"})[-2:] == ["ReportFailed", "Succeeded"]
    got = walk(defn, {"QualityGate": "fail", "ReportFailed": "fail"})
    assert got == ["QualityGate", "ReportFailed", "RunFailed"]
    catch = real()["States"]["ReportFailed"]["Catch"]
    assert [rule["Next"] for rule in catch] == ["RunFailed"]
    assert catch[0]["ResultPath"] == "$.report_error"


def two_catches() -> dict[str, Any]:
    defn = good()
    defn["States"]["F2"] = {"Type": "Fail"}
    defn["States"]["A"]["Catch"] = [
        {"ErrorEquals": ["Custom.One", "Custom.Two"], "Next": "F2"},
        {"ErrorEquals": ["States.ALL"], "Next": "F"},
    ]
    return defn


def test_walk_first_matching_catch_wins():
    defn = two_catches()
    assert walk(defn, {"A": "fail:Custom.One"}) == ["A", "F2"]
    assert walk(defn, {"A": "fail:Custom.Two"}) == ["A", "F2"]
    assert walk(defn, {"A": "fail:Other"}) == ["A", "F"]
    assert walk(defn, {"A": "fail"}) == ["A", "F"]


def test_walk_wildcards_and_uncaught_errors():
    defn = two_catches()
    defn["States"]["A"]["Catch"] = [
        {"ErrorEquals": ["States.TaskFailed"], "Next": "F2"},
        {"ErrorEquals": ["States.ALL"], "Next": "F"},
    ]
    assert walk(defn, {"A": "fail"}) == ["A", "F2"]
    assert walk(defn, {"A": "fail:Any.Name"}) == ["A", "F2"]
    assert walk(defn, {"A": "fail:States.Timeout"}) == ["A", "F"]
    with pytest.raises(
        AslError,
        match=re.escape("error 'States.Runtime' in state 'A' matches no Catch rule"),
    ):
        walk(good(), {"A": "fail:States.Runtime"})
    with pytest.raises(
        AslError,
        match=re.escape("error 'Other' in state 'A' matches no Catch rule"),
    ):
        one = good()
        one["States"]["A"]["Catch"][0]["ErrorEquals"] = ["Custom"]
        walk(one, {"A": "fail:Other"})


def test_walk_states_all_does_not_catch_data_limit_exceeded():
    with pytest.raises(
        AslError,
        match=re.escape(
            "error 'States.DataLimitExceeded' in state 'A' matches no Catch rule"
        ),
    ):
        walk(good(), {"A": "fail:States.DataLimitExceeded"})


def test_walk_inner_fail_error_is_matched_by_the_map_catch():
    defn = real()
    catch = defn["States"]["CreateViews"]["Catch"]
    catch.insert(0, {"ErrorEquals": ["ViewFailed"], "Next": "Succeeded"})
    outcomes = {"QualityChoice": "CopyToBronze", "CreateViews/CreateView": "fail"}
    assert walk(defn, outcomes)[-3:] == [
        "CreateViews/CreateView",
        "CreateViews/ViewFailed",
        "Succeeded",
    ]


def test_choice_and_pass_states_have_no_catch_or_retry():
    states = real()["States"]
    for name in ("QualityChoice", "GoldQueries"):
        assert "Catch" not in states[name]
        assert "Retry" not in states[name]
    assert states["QualityChoice"]["Default"] == "ReportRejected"


def test_create_views_map_has_no_retry():
    assert "Retry" not in real()["States"]["CreateViews"]


def payload_keys(state: dict[str, Any]) -> set[str]:
    return {key.removesuffix(".$") for key in state["Parameters"]["Payload"]}


def selected(state: dict[str, Any]) -> set[str]:
    paths = state.get("ResultSelector", {}).values()
    return {path.removeprefix("$.Payload.") for path in paths}


def test_quality_gate_payload_matches_the_handler_event():
    state = real()["States"]["QualityGate"]
    assert payload_keys(state) == set(QualityEvent.__required_keys__)
    assert selected(state) == {"passed", "counts"}
    assert selected(state) <= set(QualityResult.__annotations__)


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("ReportRejected", "rejected"),
        ("ReportSucceeded", "succeeded"),
        ("ReportFailed", "failed"),
    ],
)
def test_report_payload_matches_the_handler_event(name: str, status: str):
    state = real()["States"][name]
    assert payload_keys(state) == set(ReportEvent.__required_keys__)
    assert state["Parameters"]["Payload"]["status"] == status
    assert status in get_args(get_type_hints(ReportEvent)["status"])
    assert selected(state) == {"report_key"}
    assert selected(state) <= set(ReportResult.__annotations__)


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
    assert set(asl.PLACEHOLDER.findall(text)) == set(subs()) | set(raw())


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
        load_definition(TEMPLATE, some, raw())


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


def test_load_size_limit_is_one_mebibyte(tmp_path: Path):
    assert asl.MAX_BYTES == 1_048_576
    path = tmp_path / "m.json"
    path.write_bytes(b" " * (asl.MAX_BYTES + 1))
    with pytest.raises(
        AslError,
        match=re.escape(
            f"definition file {cut(path)} is larger than {asl.MAX_BYTES} bytes"
        ),
    ):
        load_definition(path, {})
    path.write_bytes(b"{}" + b" " * (asl.MAX_BYTES - 2))
    with pytest.raises(AslError, match=re.escape("definition has no 'StartAt' key")):
        load_definition(path, {})


def test_load_read_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = put(tmp_path, "{}")

    def boom(fd: int, mode: str, closefd: bool) -> None:
        raise OSError("boom")

    monkeypatch.setattr(asl.os, "fdopen", boom)
    with pytest.raises(
        AslError, match=re.escape(f"cannot read definition file {cut(path)}")
    ):
        load_definition(path, {})


def test_load_fifo(tmp_path: Path):
    path = tmp_path / "pipe"
    os.mkfifo(path)
    with pytest.raises(
        AslError, match=re.escape(f"definition file {cut(path)} is not a regular file")
    ):
        load_definition(path, {})


def test_load_filled_text_too_big(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = put(tmp_path, wrap('"${x}"'))
    monkeypatch.setattr(asl, "MAX_BYTES", 60)
    with pytest.raises(
        AslError, match=re.escape("definition is larger than 60 bytes after filling")
    ):
        load_definition(path, {"x": "y" * 30})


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


def wrap(body: str) -> str:
    return '{"StartAt": "S", "States": {}, "a": ' + body + "}"


def test_load_value_with_a_placeholder_is_not_filled_again(tmp_path: Path):
    path = put(tmp_path, wrap('["${x}", "${y}"]'))
    for subs_in_order in ({"x": "${y}", "y": "Z"}, {"y": "Z", "x": "${y}"}):
        got = load_definition(path, subs_in_order)
        assert got["a"] == ["${y}", "Z"]


def test_load_text_values_stay_inside_their_string(tmp_path: Path):
    path = put(tmp_path, wrap('"${x}"'))
    tricky = 'say "hi" \\ back\nnew \u00e9'
    assert load_definition(path, {"x": tricky})["a"] == tricky
    inject = '", "evil": "1'
    got = load_definition(path, {"x": inject})
    assert got["a"] == inject
    assert list(got) == ["StartAt", "States", "a"]
    inject = '"}, "States": {"x": {"Type": "Pass'
    got = load_definition(path, {"x": inject})
    assert got["a"] == inject
    assert got["States"] == {}


def test_load_raw_values_are_json(tmp_path: Path):
    path = put(tmp_path, wrap("${r}"))
    got = load_definition(path, {}, {"r": '[1, {"k": "v"}]'})
    assert got["a"] == [1, {"k": "v"}]


@pytest.mark.parametrize("bad", ["x", '1, "b": 2', "[1", ""])
def test_load_raw_value_must_be_one_json_value(tmp_path: Path, bad: str):
    path = put(tmp_path, wrap("${r}"))
    with pytest.raises(
        AslError, match=re.escape("raw substitution 'r' is not valid JSON")
    ):
        load_definition(path, {}, {"r": bad})


def test_load_raw_value_deeply_nested(tmp_path: Path):
    path = put(tmp_path, wrap("${r}"))
    with pytest.raises(AslError, match=re.escape("raw substitution 'r' is not valid")):
        load_definition(path, {}, {"r": "[" * 100000 + "]" * 100000})


def test_load_raw_value_must_be_text(tmp_path: Path):
    bad: Any = {"r": 5}
    with pytest.raises(AslError, match=re.escape("substitution 'r' must be text")):
        load_definition(put(tmp_path, "{}"), {}, bad)


def test_load_same_name_in_both_groups(tmp_path: Path):
    path = put(tmp_path, wrap("${r}"))
    with pytest.raises(AslError, match=re.escape("substitution 'r' is given twice")):
        load_definition(path, {"r": "1"}, {"r": "1"})


def test_load_terraform_escape_is_refused(tmp_path: Path):
    path = put(tmp_path, '{"a": "$${x}"}')
    with pytest.raises(
        AslError, match=re.escape("the escape '$${' is not supported in the definition")
    ):
        load_definition(path, {"x": "1"})


def test_load_unused_substitutions(tmp_path: Path):
    path = put(tmp_path, wrap('"${x}"'))
    with pytest.raises(
        AslError, match=re.escape("substitutions not used in the definition: y, z")
    ):
        load_definition(path, {"x": "1", "z": "2"}, {"y": "3"})


def test_load_long_value_is_cut(tmp_path: Path):
    with pytest.raises(AslError) as info:
        load_definition(put(tmp_path, "{}"), {"x " * 100: "v"})
    assert len(str(info.value)) < 130


def test_fill_lists_missing_names_in_sorted_order():
    with pytest.raises(
        AslError,
        match=re.escape("unsubstituted placeholders in definition: ${a}, ${b}, ${c}"),
    ):
        asl._fill('["${c}", "${a}", "${b}"]', {}, {})


def test_fill_lists_unused_names_in_sorted_order():
    with pytest.raises(
        AslError,
        match=re.escape("substitutions not used in the definition: a, b, c, d"),
    ):
        asl._fill("{}", {"c": "1", "a": "2"}, {"d": "3", "b": "4"})


def test_fill_cuts_the_message_at_300_characters():
    names = {f"name_{i:02d}": "v" for i in reversed(range(40))}
    expected = (
        "substitutions not used in the definition: name_00, name_01, "
        "name_02, name_03, name_04, name_05, name_06, name_07, name_0"
        "8, name_09, name_10, name_11, name_12, name_13, name_14, nam"
        "e_15, name_16, name_17, name_18, name_19, name_20, name_21, "
        "name_22, name_23, name_24, name_25, name_26, name_27, name_2"
    )
    with pytest.raises(AslError) as info:
        asl._fill("{}", names, {})
    assert str(info.value) == expected
    assert len(expected) == 300


PIECES = [
    "{",
    "}",
    '"',
    ":",
    ",",
    " ",
    "[",
    "]",
    "\\",
    "${a}",
    "${b}",
    "${c d}",
    "${e}",
    "${f}",
    "$${a}",
    "${",
    "$",
    '"StartAt"',
    '"States"',
    '"S"',
    "{}",
]


@given(
    st.lists(st.sampled_from(PIECES), max_size=14).map("".join),
    st.dictionaries(st.sampled_from(["a", "b"]), st.text(max_size=4)),
    st.dictionaries(
        st.sampled_from(["e", "f"]),
        st.sampled_from(["1", "[1", "x", '{"k": 1}', '"s"', ""]),
    ),
)
def test_load_only_raises_asl_errors(
    text: str, subs_in: dict[str, str], raw_in: dict[str, str]
):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "m.json"
        path.write_text(text, encoding="utf-8")
        try:
            got = load_definition(path, subs_in, raw_in)
        except AslError as error:
            event(str(error)[:24])
        else:
            event("loaded")
            assert "StartAt" in got
            assert "States" in got


def test_load_errors_by_stage(tmp_path: Path):
    path = put(tmp_path, wrap('"${a}"'))
    assert load_definition(path, {"a": "1"})["a"] == "1"
    cases = [
        (lambda: load_definition(path, {"c d": "1", "a": "1"}), "substitution name"),
        (lambda: load_definition(path, {"a": "1", "b": "2"}), "not used"),
        (lambda: load_definition(path, {}), "unsubstituted placeholders"),
        (lambda: load_definition(path, {"a": "1"}, {"e": "x"}), "raw substitution"),
        (lambda: load_definition(put(tmp_path, "$${a}"), {"a": "1"}), "the escape"),
        (lambda: load_definition(put(tmp_path, "{,"), {}), "not valid JSON"),
    ]
    for call, part in cases:
        with pytest.raises(AslError, match=re.escape(part)):
            call()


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


ERRORS_TEXT = "ErrorEquals must be a non-empty list of text"
RETRY_CASES = [
    ({}, f"state 'A' Retry[0] {ERRORS_TEXT}"),
    ({"ErrorEquals": []}, f"state 'A' Retry[0] {ERRORS_TEXT}"),
    ({"ErrorEquals": "States.ALL"}, f"state 'A' Retry[0] {ERRORS_TEXT}"),
    ({"ErrorEquals": [1]}, f"state 'A' Retry[0] {ERRORS_TEXT}"),
    ({"ErrorEquals": [""]}, f"state 'A' Retry[0] {ERRORS_TEXT}"),
    (
        {"ErrorEquals": ["X"], "IntervalSeconds": 0},
        "state 'A' Retry[0] IntervalSeconds must be a whole number, 1 or more",
    ),
    (
        {"ErrorEquals": ["X"], "IntervalSeconds": 1.5},
        "state 'A' Retry[0] IntervalSeconds must be a whole number, 1 or more",
    ),
    (
        {"ErrorEquals": ["X"], "IntervalSeconds": True},
        "state 'A' Retry[0] IntervalSeconds must be a whole number, 1 or more",
    ),
    (
        {"ErrorEquals": ["X"], "MaxAttempts": -1},
        "state 'A' Retry[0] MaxAttempts must be a whole number, 0 or more",
    ),
    (
        {"ErrorEquals": ["X"], "MaxAttempts": "3"},
        "state 'A' Retry[0] MaxAttempts must be a whole number, 0 or more",
    ),
    (
        {"ErrorEquals": ["X"], "BackoffRate": 0.5},
        "state 'A' Retry[0] BackoffRate must be a number, 1.0 or more",
    ),
    (
        {"ErrorEquals": ["X"], "BackoffRate": "2"},
        "state 'A' Retry[0] BackoffRate must be a number, 1.0 or more",
    ),
    (
        {"ErrorEquals": ["X"], "BackoffRate": True},
        "state 'A' Retry[0] BackoffRate must be a number, 1.0 or more",
    ),
]


@pytest.mark.parametrize(("rule", "message"), RETRY_CASES)
def test_validate_retry_rule_fields(rule: dict[str, Any], message: str):
    defn = good()
    defn["States"]["A"]["Retry"] = [rule]
    assert problems(defn) == [message]


def test_validate_retry_rule_edge_values_are_fine():
    defn = good()
    defn["States"]["A"]["Retry"] = [
        {
            "ErrorEquals": ["X"],
            "IntervalSeconds": 1,
            "MaxAttempts": 0,
            "BackoffRate": 1,
        },
        {"ErrorEquals": ["States.ALL"], "BackoffRate": 1.5},
    ]
    assert problems(defn) == []


def test_validate_catch_rule_ignores_retry_only_fields():
    defn = good()
    defn["States"]["A"]["Catch"] = [
        {
            "ErrorEquals": ["States.ALL"],
            "Next": "F",
            "IntervalSeconds": 0,
            "BackoffRate": 0.5,
        }
    ]
    assert problems(defn) == []


def test_validate_retry_rule_not_object():
    defn = good()
    defn["States"]["A"]["Retry"] = [5]
    assert problems(defn) == ["state 'A' Retry[0] must be an object"]


def test_validate_catch_rule_error_equals():
    defn = good()
    defn["States"]["A"]["Catch"][0]["ErrorEquals"] = []
    assert problems(defn) == [f"state 'A' Catch[0] {ERRORS_TEXT}"]


@pytest.mark.parametrize("key", ["Retry", "Catch"])
def test_validate_states_all_must_be_in_the_last_rule(key: str):
    defn = good()
    rule = {"ErrorEquals": ["States.ALL"], "Next": "F"}
    other = {"ErrorEquals": ["X"], "Next": "S"}
    defn["States"]["A"][key] = [rule, other]
    assert problems(defn) == [
        f"state 'A' {key}[0] has States.ALL, which must be in the last rule"
    ]
    defn["States"]["A"][key] = [other, rule]
    assert problems(defn) == []


@pytest.mark.parametrize("key", ["Retry", "Catch"])
def test_validate_states_all_must_be_alone(key: str):
    defn = good()
    rule = {"ErrorEquals": ["X", "States.ALL"], "Next": "F"}
    defn["States"]["A"][key] = [rule]
    assert problems(defn) == [f"state 'A' {key}[0] has States.ALL, which must be alone"]


@pytest.mark.parametrize("resource", [None, "", 5])
def test_validate_task_needs_a_resource(resource: Any):
    defn = good()
    if resource is None:
        del defn["States"]["A"]["Resource"]
    else:
        defn["States"]["A"]["Resource"] = resource
    assert problems(defn) == ["state 'A' has no Resource"]


def test_validate_fail_error_and_cause_are_text():
    defn = good()
    defn["States"]["F"] = {"Type": "Fail", "Error": 5, "Cause": ["x"]}
    assert problems(defn) == [
        "state 'F' Error must be text",
        "state 'F' Cause must be text",
    ]
    defn["States"]["F"] = {"Type": "Fail", "Error": "E", "Cause": "C"}
    assert problems(defn) == []


def test_validate_state_name_length():
    defn = good()
    defn["States"]["A"]["Next"] = "n" * 81
    defn["States"]["n" * 81] = {"Type": "Pass", "Next": "S"}
    assert problems(defn) == [
        f"state name {('n' * 81)!r:.80} is longer than 80 characters"
    ]
    del defn["States"]["n" * 81]
    defn["States"]["n" * 80] = {"Type": "Pass", "Next": "S"}
    defn["States"]["A"]["Next"] = "n" * 80
    assert problems(defn) == []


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
    expected = "must be 'ok', 'fail' or 'fail:<error name>'"
    for bad in ("no", "fail:", "failed"):
        with pytest.raises(
            AslError, match=re.escape(f"outcome {bad!r} for state 'A' {expected}")
        ):
            walk(good(), {"A": bad})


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
        out["CreateViews/CreateView"] = draw(st.sampled_from(["ok", "fail"]))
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


def state_at(defn: dict[str, Any], key: str) -> dict[str, Any]:
    scope = defn
    *parents, last = key.split("/")
    for part in parents:
        scope = scope["States"][part]["ItemProcessor"]
    found: dict[str, Any] = scope["States"][last]
    return found


def edges_from(defn: dict[str, Any], key: str) -> set[str]:
    state = state_at(defn, key)
    prefix = key.rpartition("/")[0] + "/" if "/" in key else ""
    found = {prefix + state["Next"]} if "Next" in state else set()
    found |= {prefix + rule["Next"] for rule in state.get("Catch", [])}
    found |= {prefix + rule["Next"] for rule in state.get("Choices", [])}
    if "Default" in state:
        found.add(prefix + state["Default"])
    if state["Type"] == "Map":
        found.add(f"{key}/{state['ItemProcessor']['StartAt']}")
    if state["Type"] in ("Succeed", "Fail") and prefix:
        found |= edges_from(defn, prefix[:-1])
    return found


@given(outcome_sets())
def test_walk_follows_each_edge(outcomes: dict[str, str]):
    defn = real()
    got = walk(defn, outcomes)
    for here, there in zip(got, got[1:], strict=False):
        assert there in edges_from(defn, here)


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
                "Resource": st.just("r"),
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
