import re

import pytest
from hypothesis import given
from hypothesis import strategies as st
from synthbiz.cli import main

from ledgerpipe.landing import read_table
from ledgerpipe.planting import Counts, plant
from ledgerpipe.quality import (
    SAMPLE_SIZE,
    SEVERITY,
    CheckResult,
    QualityError,
    Tally,
    is_blocking,
    run_checks,
)
from ledgerpipe.schema import TABLES

DEFAULTS = {"string": "x", "integer": "0", "date": "2025-01-15"}


def make(table, **given):
    row = {c.name: DEFAULTS[c.type] for c in TABLES[table].columns}
    row.update(given)
    return row


def line(n, je, debit=0, credit=0, **more):
    cells = {
        "line_id": f"JL-{n}",
        "je_id": je,
        "debit_cents": str(debit),
        "credit_cents": str(credit),
        "period": "2025-01",
        "account_id": "1000",
    }
    cells.update(more)
    return make("journal_lines", **cells)


def pick(results, name, table):
    found = [r for r in results if r.name == name and r.table == table]
    assert len(found) == 1
    return found[0]


def ledger(lines, **extra):
    base = {
        "chart_of_accounts": [make("chart_of_accounts", account_id="1000")],
        "journal_lines": lines,
    }
    base.update(extra)
    return base


def full(**extra):
    base = ledger(
        [line(1, "JE-1", debit=100), line(2, "JE-1", credit=100)],
        vendors=[make("vendors", vendor_id="V-1")],
        customers=[make("customers", customer_id="C-1")],
        ap_invoices=[
            make(
                "ap_invoices",
                invoice_id="API-1",
                vendor_id="V-1",
                amount_cents="100",
                expense_account_id="1000",
                je_id="JE-1",
            )
        ],
        ap_payments=[
            make(
                "ap_payments",
                payment_id="P-1",
                vendor_id="V-1",
                invoice_id="API-1",
                amount_cents="100",
                je_id="JE-1",
            )
        ],
        ar_invoices=[
            make(
                "ar_invoices",
                invoice_id="ARI-1",
                customer_id="C-1",
                revenue_account_id="1000",
                amount_cents="100",
                je_id="JE-1",
            )
        ],
        ar_receipts=[
            make(
                "ar_receipts",
                receipt_id="R-1",
                customer_id="C-1",
                invoice_id="ARI-1",
                amount_cents="100",
                je_id="JE-1",
            )
        ],
        bank_transactions=[make("bank_transactions", bank_txn_id="B-1")],
        reconciling_items=[make("reconciling_items")],
    )
    base.update(extra)
    return base


def test_hand_derived_clean_ledger():
    results = run_checks(full())
    assert not is_blocking(results)
    assert all(r.failed_rows == 0 for r in results)
    assert pick(results, "subledger_ties_to_entry", "ap_invoices").failed_rows == 0
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 0
    names = {r.name for r in results if r.table == "journal_lines"}
    assert names == {
        "table_present",
        "table_not_empty",
        "primary_key_not_null",
        "primary_key_unique",
        "foreign_key_resolves",
        "integer_cents_parse",
        "amount_not_negative",
        "period_format",
        "entry_balanced",
    }


def test_hand_derived_each_failure():
    tables = ledger(
        [
            line(1, "JE-1", debit=500),
            line(2, "JE-1", credit=499),
            line(3, "JE-2", debit=100, period="2025-13"),
            line(4, "JE-2", credit=100, account_id="9999"),
            line(4, "JE-3", debit=-5),
            line(6, "JE-3", credit=-5),
            line(7, "JE-4", debit="1_0"),
            line(8, "JE-4", debit=""),
        ]
    )
    results = run_checks(tables)
    assert pick(results, "entry_balanced", "journal_lines").sample_ids == ("JE-1",)
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 1
    assert pick(results, "period_format", "journal_lines").sample_ids == ("JL-3",)
    fk = pick(results, "foreign_key_resolves", "journal_lines")
    assert (fk.failed_rows, fk.sample_ids) == (1, ("JL-4",))
    assert pick(results, "primary_key_unique", "journal_lines").sample_ids == ("JL-4",)
    assert pick(results, "amount_not_negative", "journal_lines").failed_rows == 2
    assert pick(results, "integer_cents_parse", "journal_lines").failed_rows == 2
    assert is_blocking(results)


def test_tie_failure_and_missing_entry_are_separate():
    inv = [
        make("ap_invoices", invoice_id="API-1", amount_cents="400", je_id="JE-1"),
        make("ap_invoices", invoice_id="API-2", amount_cents="500", je_id="JE-1"),
        make("ap_invoices", invoice_id="API-3", amount_cents="500", je_id="JE-9"),
        make("ap_invoices", invoice_id="API-4", amount_cents="x", je_id="JE-1"),
    ]
    results = run_checks(
        ledger(
            [line(1, "JE-1", debit=500), line(2, "JE-1", credit=500)], ap_invoices=inv
        )
    )
    assert pick(results, "subledger_ties_to_entry", "ap_invoices").sample_ids == (
        "API-1",
    )
    assert pick(results, "foreign_key_resolves", "ap_invoices").failed_rows >= 1
    assert pick(results, "integer_cents_parse", "ap_invoices").sample_ids == ("API-4",)


def test_foreign_key_to_non_key_column_and_empty_value():
    inv = [make("ap_invoices", invoice_id="API-1", je_id="")]
    results = run_checks(ledger([line(1, "JE-1")], ap_invoices=inv))
    assert "API-1" in pick(results, "foreign_key_resolves", "ap_invoices").sample_ids


def test_empty_primary_key_and_duplicates_exact():
    customers = [
        make("customers", customer_id=""),
        make("customers", customer_id="C-1"),
        make("customers", customer_id="C-1"),
        make("customers", customer_id="C-1"),
    ]
    results = run_checks({"customers": customers})
    assert pick(results, "primary_key_not_null", "customers").failed_rows == 1
    assert pick(results, "primary_key_unique", "customers").failed_rows == 2


def test_composite_primary_key():
    rows = [
        make("reconciling_items", month_end="2025-01-31", ref_id="R-1"),
        make("reconciling_items", month_end="2025-02-28", ref_id="R-1"),
        make("reconciling_items", month_end="2025-01-31", ref_id="R-1"),
    ]
    result = pick(
        run_checks({"reconciling_items": rows}),
        "primary_key_unique",
        "reconciling_items",
    )
    assert result.failed_rows == 1
    assert result.sample_ids == ("2025-01-31|R-1",)


def test_missing_and_empty_tables():
    results = run_checks({"customers": []})
    assert pick(results, "table_not_empty", "customers").failed_rows == 1
    assert pick(results, "table_present", "vendors").failed_rows == 1
    assert pick(results, "table_present", "vendors").sample_ids == ("vendors",)
    assert not any(r.table == "vendors" and r.name != "table_present" for r in results)
    assert is_blocking(results)


def test_missing_parent_table_does_not_flag_children():
    inv = [make("ap_invoices", invoice_id="API-1")]
    results = run_checks({"ap_invoices": inv})
    assert pick(results, "foreign_key_resolves", "ap_invoices").failed_rows == 0


def test_negative_allowed_on_bank_and_reconciling():
    rows = [make("bank_transactions", bank_txn_id="B-1", amount_cents="-300")]
    results = run_checks(full(bank_transactions=rows))
    assert not any(
        r.name == "amount_not_negative" and r.table == "bank_transactions"
        for r in results
    )
    assert not is_blocking(results)


def test_duplicate_payment_is_warn_only():
    base = {"vendor_id": "V-1", "invoice_id": "API-1", "amount_cents": "100"}
    pays = [
        make("ap_payments", payment_id="P-1", je_id="JE-1", **base),
        make("ap_payments", payment_id="P-2", je_id="JE-1", **base),
    ]
    results = run_checks(full(ap_payments=pays))
    dup = pick(results, "duplicate_payment", "ap_payments")
    assert (dup.severity, dup.failed_rows, dup.sample_ids) == ("warn", 1, ("P-2",))
    assert not is_blocking(results)


def test_different_amount_is_not_a_duplicate_payment():
    base = {"vendor_id": "V-1", "invoice_id": "API-1", "je_id": "JE-1"}
    pays = [
        make("ap_payments", payment_id="P-1", amount_cents="100", **base),
        make("ap_payments", payment_id="P-2", amount_cents="101", **base),
    ]
    results = run_checks(full(ap_payments=pays))
    assert pick(results, "duplicate_payment", "ap_payments").failed_rows == 0


def test_errors_are_clean():
    with pytest.raises(QualityError, match=re.escape("nope: unknown table")):
        run_checks({"nope": []})
    with pytest.raises(QualityError, match=re.escape("vendors: row has no column")):
        run_checks({"vendors": [{"vendor_id": "V-1"}]})


def test_tally_keeps_smallest_distinct_samples_sorted():
    tally = Tally()
    for key in ["k9", "k3", "k3", "k1", "k8", "k7", "k6", "k5", "k2", "k4"]:
        tally.add(key)
    assert tally.count == 10
    assert tally.samples == ["k1", "k2", "k3", "k4", "k5"]
    assert len(tally.samples) == SAMPLE_SIZE


def test_severity_table_covers_every_result():
    results = run_checks(full())
    for r in results:
        assert SEVERITY[r.name] == r.severity
    assert {r.severity for r in results} <= {"error", "warn"}
    assert CheckResult("a", "b", "warn", 0, ()).failed_rows == 0


@st.composite
def balanced(draw):
    entries = draw(st.integers(min_value=1, max_value=8))
    lines = []
    for e in range(entries):
        amount = draw(st.integers(min_value=1, max_value=10**9))
        lines.append(line(f"{e}-1", f"JE-{e}", debit=amount))
        lines.append(line(f"{e}-2", f"JE-{e}", credit=amount))
    return lines


@given(balanced())
def test_random_balanced_entries_pass(lines):
    results = run_checks(ledger(lines))
    assert all(r.failed_rows == 0 for r in results if r.table == "journal_lines")


@given(balanced(), st.data())
def test_one_cent_change_fails_exactly_that_entry(lines, data):
    index = data.draw(st.integers(min_value=0, max_value=len(lines) - 1))
    changed = [dict(r) for r in lines]
    column = "debit_cents" if int(changed[index]["debit_cents"]) else "credit_cents"
    changed[index][column] = str(int(changed[index][column]) + 1)
    result = pick(run_checks(ledger(changed)), "entry_balanced", "journal_lines")
    assert result.failed_rows == 1
    assert result.sample_ids == (changed[index]["je_id"],)


@given(st.lists(st.sampled_from(["C-1", "C-2", "C-3", "C-4"]), max_size=20))
def test_duplicate_keys_counted_exactly(keys):
    rows = [make("customers", customer_id=k) for k in keys]
    result = pick(run_checks({"customers": rows}), "primary_key_unique", "customers")
    assert result.failed_rows == len(keys) - len(set(keys))


@given(st.dictionaries(st.sampled_from(["debit_cents", "credit_cents"]), st.text()))
def test_arbitrary_cell_text_never_raises_other_errors(cells):
    rows = [line(1, "JE-1", **cells)]
    run_checks(ledger(rows))


@pytest.fixture(scope="module")
def batch(tmp_path_factory):
    out = tmp_path_factory.mktemp("quality") / "batch"
    args = ["generate", "--seed", "42", "--months", "12", "--size", "small"]
    assert main([*args, "--format", "csv", "--out", str(out)]) == 0
    tables = {}
    for table in TABLES:
        with (out / f"{table}.csv").open("r", encoding="utf-8", newline="") as f:
            tables[table] = list(read_table(f, table))
    return tables


def test_seed_42_batch_is_not_blocking(batch):
    results = run_checks(batch)
    assert not is_blocking(results)
    assert all(r.failed_rows == 0 for r in results if r.severity == "error")
    assert all(len(batch[t]) > 0 for t in TABLES)
    dup = pick(results, "duplicate_payment", "ap_payments")
    assert dup.severity == "warn"
    assert dup.failed_rows > 0


def test_planted_errors_are_flagged_with_exact_counts(batch):
    out, planted = plant(batch, 7, Counts(2, 3, 1, 2, 2))
    results = run_checks(out)
    assert is_blocking(results)
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 2
    assert pick(results, "foreign_key_resolves", "journal_lines").failed_rows == 3
    assert pick(results, "primary_key_unique", "customers").failed_rows == 1
    assert pick(results, "period_format", "journal_lines").failed_rows == 2
    assert pick(results, "amount_not_negative", "ap_invoices").failed_rows == 2
    assert pick(results, "amount_not_negative", "ap_invoices").sample_ids == tuple(
        sorted(planted.negative_cents)
    )
    assert pick(results, "entry_balanced", "journal_lines").sample_ids == tuple(
        planted.unbalanced
    )
    expected = {}
    unbalanced = set(planted.unbalanced)
    for table in ("ap_invoices", "ap_payments", "ar_invoices", "ar_receipts"):
        key = TABLES[table].primary_key[0]
        rows = out[table]
        ids = {r[key] for r in rows if r["je_id"] in unbalanced}
        if table == "ap_invoices":
            ids |= set(planted.negative_cents)
        expected[table] = ids
        got = pick(results, "subledger_ties_to_entry", table)
        assert got.failed_rows == len(ids)
    assert sum(len(v) for v in expected.values()) >= 2
