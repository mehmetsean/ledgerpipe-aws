import errno
import os
import tempfile
import tracemalloc
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bench_helpers import common, pandas_baseline, run
from conftest import exact
from ledgerpipe.planting import Counts, plant
from ledgerpipe.quality import CheckResult


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    base = tmp_path_factory.mktemp("bench")
    return common.generate("small", 3, base / "csv")


def by_name(results, name, table):
    found = [r for r in results if r.name == name and r.table == table]
    assert len(found) == 1
    return found[0]


def test_streaming_and_pandas_agree_on_generated_data(folder):
    streamed = run.stream_checks(folder)
    assert len(streamed) > 40
    run.assert_equal(streamed, pandas_baseline.pandas_checks(folder))


def test_both_find_a_hand_planted_unbalanced_entry(folder, tmp_path):
    tables = common.read_all(folder)
    first = tables["journal_lines"][0]
    first["debit_cents"] = str(int(first["debit_cents"]) + 1)
    out = common.write_all(tables, tmp_path / "one")
    for results in (run.stream_checks(out), pandas_baseline.pandas_checks(out)):
        found = by_name(results, "entry_balanced", "journal_lines")
        assert found.failed_rows == 1
        assert found.sample_ids == (first["je_id"],)
    run.assert_equal(run.stream_checks(out), pandas_baseline.pandas_checks(out))


def test_both_flag_an_empty_table_and_a_double_foreign_key_failure(folder, tmp_path):
    tables = common.read_all(folder)
    tables["bank_transactions"] = []
    payment = tables["ap_payments"][0]
    payment["vendor_id"] = "NOPE-V"
    payment["invoice_id"] = "NOPE-I"
    out = common.write_all(tables, tmp_path / "two")
    for results in (run.stream_checks(out), pandas_baseline.pandas_checks(out)):
        empty = by_name(results, "table_not_empty", "bank_transactions")
        assert (empty.failed_rows, empty.sample_ids) == (1, ("bank_transactions",))
        keys = by_name(results, "foreign_key_resolves", "ap_payments")
        assert keys.failed_rows == 2
        assert keys.sample_ids == (payment["payment_id"],)
    run.assert_equal(run.stream_checks(out), pandas_baseline.pandas_checks(out))


def test_long_keys_are_cut_the_same_way(folder, tmp_path):
    tables = common.read_all(folder)
    tables["customers"][0]["customer_id"] = "C" * 100
    out = common.write_all(tables, tmp_path / "long")
    results = pandas_baseline.pandas_checks(out)
    found = by_name(results, "foreign_key_resolves", "ar_invoices")
    assert found.failed_rows > 0
    assert all(len(s) <= 83 for s in found.sample_ids)
    run.assert_equal(run.stream_checks(out), results)


@settings(max_examples=12)
@given(
    st.integers(0, 4),
    st.tuples(*[st.integers(0, 2)] * 5),
)
def test_planted_errors_give_equal_results(folder, seed, numbers):
    planted, _ = plant(common.read_all(folder), seed, Counts(*numbers))
    with tempfile.TemporaryDirectory() as name:
        out = common.write_all(planted, Path(name))
        streamed = run.stream_checks(out)
        run.assert_equal(streamed, pandas_baseline.pandas_checks(out))
    failed = {r.name for r in streamed if r.failed_rows}
    assert ("entry_balanced" in failed) == (numbers[0] > 0)
    assert ("period_format" in failed) == (numbers[3] > 0)


@pytest.mark.parametrize(
    "bad", ["", "2025-02-30", "2025-1-5", "20250105", "0000-01-01", "9999-12-31"]
)
def test_both_agree_on_odd_dates_and_two_sided_lines(folder, tmp_path, bad):
    tables = common.read_all(folder)
    for name, column in (
        ("journal_lines", "posting_date"),
        ("ap_invoices", "due_date"),
        ("bank_transactions", "bank_date"),
    ):
        tables[name][0][column] = bad
    tables["journal_lines"][1]["debit_cents"] = "7"
    tables["journal_lines"][1]["credit_cents"] = "7"
    out = common.write_all(tables, tmp_path / "dates")
    results = pandas_baseline.pandas_checks(out)
    run.assert_equal(run.stream_checks(out), results)
    wrong = 0 if bad == "9999-12-31" else 1
    assert by_name(results, "date_parse", "journal_lines").failed_rows == wrong
    optional = 0 if bad in ("", "9999-12-31") else 1
    assert by_name(results, "date_parse", "bank_transactions").failed_rows == optional
    assert by_name(results, "line_one_sided", "journal_lines").failed_rows == 1


def test_assert_equal_fails_on_any_difference(folder):
    good = run.stream_checks(folder)
    run.assert_equal(good, list(good))
    changed = list(good)
    changed[3] = replace(changed[3], failed_rows=changed[3].failed_rows + 1)
    with pytest.raises(AssertionError) as caught:
        run.assert_equal(good, changed)
    assert str(caught.value).startswith("results differ: CheckResult(")
    message = "result count differs: 3 and 2"
    with pytest.raises(AssertionError, match=exact(message)):
        run.assert_equal(good[:3], good[:2])
    other = [CheckResult("x", "t", "error", 0, ())]
    with pytest.raises(AssertionError, match="results differ"):
        run.assert_equal(good[:1], other)


def test_median_seconds_uses_the_middle_run(monkeypatch):
    ticks = iter([0.0, 1.0, 1.0, 3.0, 3.0, 6.0])
    monkeypatch.setattr(run.time, "perf_counter", lambda: next(ticks))
    calls = []
    assert run.median_seconds(lambda: calls.append(1), runs=3) == 2.0
    assert len(calls) == 3


def test_peak_bytes_sees_a_big_allocation_and_stops_tracing():
    def job():
        data = bytearray(2_000_000)
        return len(data)

    assert run.peak_bytes(job) >= 2_000_000
    assert not tracemalloc.is_tracing()


def test_peak_bytes_stops_tracing_when_the_job_fails():
    def job():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match=exact("boom")):
        run.peak_bytes(job)
    assert not tracemalloc.is_tracing()


def test_render_puts_the_bytes_tables_first():
    rows = [("dim_account", 10, 20, 20), ("fct_gl_line", 100, 50, 4)]
    text = run.render([("small", 12, rows)], [("small", 12, 0.5, 1.25, 7, 9)])
    assert text.index("## Bytes scanned") < text.index("## Quality checks")
    assert "| fct_gl_line | 100 | 50 | 4 | 25.0x |" in text
    assert "| small | 12 | 0.500 | 1.250 | 7 | 9 |" in text
    assert "not the AWS\ncost driver" in text
    assert "python benchmarks/run.py --write docs/benchmark.md" in text
    assert "Machine: " in text


def test_quick_mode_prints_and_returns_zero(capsys):
    assert run.main(["--quick"]) == 0
    assert "quick benchmark: results equal" in capsys.readouterr().out


def test_write_option_saves_one_file(monkeypatch, tmp_path):
    monkeypatch.setattr(run, "run_full", lambda: "text")
    target = tmp_path / "out.md"
    assert run.main(["--write", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == "text"


def test_write_option_under_a_file_is_a_clean_error(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run, "run_full", lambda: "text")
    blocker = tmp_path / "file.txt"
    blocker.write_text("keep", encoding="utf-8")
    target = blocker / "out.md"
    assert run.main(["--write", str(target)]) == 2
    reason = os.strerror(errno.ENOTDIR)
    assert capsys.readouterr().err == f"error: cannot write {str(target)!r}: {reason}\n"
    assert blocker.read_text(encoding="utf-8") == "keep"


def test_write_option_on_a_folder_is_a_clean_error(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run, "run_full", lambda: "text")
    assert run.main(["--write", str(tmp_path)]) == 2
    reason = os.strerror(errno.EISDIR)
    assert (
        capsys.readouterr().err == f"error: cannot write {str(tmp_path)!r}: {reason}\n"
    )


def test_print_option_without_write(monkeypatch, capsys):
    monkeypatch.setattr(run, "run_full", lambda: "shown")
    assert run.main([]) == 0
    assert capsys.readouterr().out == "shown\n"


def test_unbalanced_helper_handles_one_sided_entries():
    debits = pd.Series([5, 7], index=["A", "B"])
    credits = pd.Series([5], index=["A"])
    assert list(pandas_baseline.unbalanced(debits, credits)) == ["B"]
