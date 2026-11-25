import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from asl_helpers import GOLD
from ledgerpipe import steps
from ledgerpipe.steps import (
    RunFailed,
    StepError,
    bronze_key,
    fail,
    gold_files,
    quality_branch,
    silver_prefix,
)


def test_bronze_key():
    assert bronze_key("customers", "b1") == "bronze/customers/batch_id=b1/customers.csv"


def test_silver_prefix():
    assert silver_prefix("journal_lines", "b-2") == (
        "silver/journal_lines/batch_id=b-2/"
    )


def test_unknown_table():
    with pytest.raises(StepError, match=re.escape("unknown table 'nope'")):
        bronze_key("nope", "b1")
    with pytest.raises(StepError, match=re.escape("unknown table 'nope'")):
        silver_prefix("nope", "b1")


@pytest.mark.parametrize("bad", ["", "B1", "a_b", "a/b", "x" * 41])
def test_bad_batch_id(bad: str):
    shown = repr(bad)[:80]
    with pytest.raises(
        StepError, match=re.escape(f"batch_id {shown} must match [a-z0-9-]{{1,40}}")
    ):
        bronze_key("customers", bad)


def test_batch_id_at_limit():
    assert bronze_key("customers", "a" * 40).endswith("customers.csv")


def test_gold_files_in_name_order():
    assert gold_files(GOLD) == [
        "01_dim_account.sql",
        "02_fct_gl_line.sql",
        "03_fct_trial_balance_monthly.sql",
        "04_rpt_income_statement_monthly.sql",
        "05_rpt_balance_sheet_monthly.sql",
        "06_rpt_ar_aging.sql",
        "07_rpt_ap_aging.sql",
    ]


def test_gold_files_ignores_other_files(tmp_path: Path):
    (tmp_path / "b.sql").write_text("x", encoding="utf-8")
    (tmp_path / "a.sql").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    assert gold_files(tmp_path) == ["a.sql", "b.sql"]


def test_gold_files_not_a_folder(tmp_path: Path):
    with pytest.raises(
        StepError, match=re.escape(f"{str(tmp_path / 'x')[:80]!r} is not a folder")
    ):
        gold_files(tmp_path / "x")


def test_quality_branch():
    assert quality_branch({"passed": True}) == "copy_to_bronze"
    assert quality_branch({"passed": False}) == "report_rejected"


@pytest.mark.parametrize(
    "result", [{}, {"passed": None}, {"passed": "yes"}, {"passed": 1}]
)
def test_quality_branch_rejects_anything_but_true(result: dict[str, object]):
    assert quality_branch(result) == "report_rejected"


def test_fail_raises_and_cuts_the_reason():
    with pytest.raises(RunFailed, match=re.escape("run stopped: bad")):
        fail("bad")
    with pytest.raises(RunFailed) as info:
        fail("x" * 200)
    assert str(info.value) == "run stopped: " + "x" * 80


GOOD = {
    "batch_id": "b-1",
    "landing_bucket": "my-landing",
    "report_bucket": "my-report",
}


class Calls:
    def __init__(self) -> None:
        self.seen: list[tuple[object, object]] = []

    def __call__(self, event: Mapping[str, Any], context: object) -> dict[str, str]:
        self.seen.append((event, context))
        return {"ok": "yes"}


def test_run_quality_gate_passes_a_good_event(monkeypatch: pytest.MonkeyPatch):
    calls = Calls()
    monkeypatch.setattr(steps.quality_gate, "handler", calls)
    assert steps.run_quality_gate(GOOD) == {"ok": "yes"}
    assert calls.seen == [(GOOD, None)]


def test_run_report_handler_passes_a_good_event(monkeypatch: pytest.MonkeyPatch):
    calls = Calls()
    monkeypatch.setattr(steps.run_report, "handler", calls)
    event = {"batch_id": "b-1", "report_bucket": "my-report"}
    assert steps.run_report_handler(event) == {"ok": "yes"}
    assert calls.seen == [(event, None)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"batch_id": "B1"}, "batch_id 'B1' must match [a-z0-9-]{1,40}"),
        ({"batch_id": "a/b"}, "batch_id 'a/b' must match [a-z0-9-]{1,40}"),
        ({"batch_id": 2026}, "value 2026 must be text"),
        ({"batch_id": None}, "value None must be text"),
        ({"landing_bucket": "UP"}, "landing_bucket 'UP' must match"),
        ({"landing_bucket": "a"}, "landing_bucket 'a' must match"),
        ({"landing_bucket": "-ab"}, "landing_bucket '-ab' must match"),
        ({"landing_bucket": "a" * 64}, "landing_bucket " + repr("a" * 64)[:80]),
        ({"landing_bucket": "a_b"}, "landing_bucket 'a_b' must match"),
        ({"landing_bucket": 5}, "value 5 must be text"),
        ({"report_bucket": "x/y"}, "report_bucket 'x/y' must match"),
    ],
)
def test_bad_event_never_reaches_the_gate(
    change: dict[str, object], message: str, monkeypatch: pytest.MonkeyPatch
):
    calls = Calls()
    monkeypatch.setattr(steps.quality_gate, "handler", calls)
    with pytest.raises(StepError, match=re.escape(message)):
        steps.run_quality_gate({**GOOD, **change})
    assert calls.seen == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"batch_id": "B1"}, "batch_id 'B1' must match [a-z0-9-]{1,40}"),
        ({"batch_id": 2026}, "value 2026 must be text"),
        ({"report_bucket": "x/y"}, "report_bucket 'x/y' must match"),
        ({"report_bucket": None}, "value None must be text"),
    ],
)
def test_bad_event_never_reaches_the_report(
    change: dict[str, object], message: str, monkeypatch: pytest.MonkeyPatch
):
    calls = Calls()
    monkeypatch.setattr(steps.run_report, "handler", calls)
    event = {"batch_id": "b-1", "report_bucket": "my-report", **change}
    with pytest.raises(StepError, match=re.escape(message)):
        steps.run_report_handler(event)
    assert calls.seen == []


def test_missing_keys_are_refused(monkeypatch: pytest.MonkeyPatch):
    calls = Calls()
    monkeypatch.setattr(steps.quality_gate, "handler", calls)
    with pytest.raises(StepError, match=re.escape("batch_id '' must match")):
        steps.run_quality_gate({})
    with pytest.raises(StepError, match=re.escape("landing_bucket '' must match")):
        steps.run_quality_gate({"batch_id": "b"})
    assert calls.seen == []


def test_bucket_name_limits():
    assert steps.BUCKET.fullmatch("a" * 63)
    assert steps.BUCKET.fullmatch("abc")
    assert not steps.BUCKET.fullmatch("a" * 64)
    assert not steps.BUCKET.fullmatch("ab")
