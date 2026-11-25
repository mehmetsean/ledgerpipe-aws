import re
from pathlib import Path

import pytest

from asl_helpers import GOLD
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
