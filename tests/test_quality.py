import re
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from synthbiz.cli import main

from ledger_checks import (
    bad_periods,
    duplicate_keys,
    negative_amounts,
    orphan_accounts,
    real_date,
    two_sided_lines,
    unbalanced_entries,
)
from ledgerpipe.landing import read_table
from ledgerpipe.planting import Counts, plant
from ledgerpipe.quality import (
    ORDER,
    SAMPLE_SIZE,
    SEVERITY,
    QualityError,
    Tally,
    is_blocking,
    run_checks,
)
from ledgerpipe.schema import TABLES
from ledgerpipe.transform import TransformError, cast_row

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {"string": "x", "integer": "0", "date": "2025-01-15"}
CLEAN_SEED = 42
CLEAN_MONTHS = 12
CLEAN_SIZE = "small"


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
        "date_parse",
        "line_one_sided",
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
        make(
            "ap_invoices",
            expense_account_id="1000",
            invoice_id="API-1",
            amount_cents="400",
            je_id="JE-1",
        ),
        make(
            "ap_invoices",
            expense_account_id="1000",
            invoice_id="API-2",
            amount_cents="500",
            je_id="JE-1",
        ),
        make(
            "ap_invoices",
            expense_account_id="1000",
            invoice_id="API-3",
            amount_cents="500",
            je_id="JE-9",
        ),
        make(
            "ap_invoices",
            expense_account_id="1000",
            invoice_id="API-4",
            amount_cents="x",
            je_id="JE-1",
        ),
    ]
    results = run_checks(
        ledger(
            [line(1, "JE-1", debit=500), line(2, "JE-1", credit=500)], ap_invoices=inv
        )
    )
    assert pick(results, "subledger_ties_to_entry", "ap_invoices").sample_ids == (
        "API-1",
    )
    fk = pick(results, "foreign_key_resolves", "ap_invoices")
    assert (fk.failed_rows, fk.sample_ids) == (1, ("API-3",))
    assert pick(results, "subledger_ties_to_entry", "ap_invoices").failed_rows == 1
    assert pick(results, "integer_cents_parse", "ap_invoices").sample_ids == ("API-4",)


def test_empty_foreign_key_value_is_unresolved():
    inv = [make("ap_invoices", expense_account_id="1000", invoice_id="API-1", je_id="")]
    results = run_checks(ledger([line(1, "JE-1")], ap_invoices=inv))
    fk = pick(results, "foreign_key_resolves", "ap_invoices")
    assert (fk.failed_rows, fk.sample_ids) == (1, ("API-1",))
    assert pick(results, "subledger_ties_to_entry", "ap_invoices").failed_rows == 0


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
    inv = [make("ap_invoices", expense_account_id="1000", invoice_id="API-1")]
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


@pytest.fixture(scope="module")
def batch(tmp_path_factory):
    out = tmp_path_factory.mktemp("quality") / "batch"
    args = ["generate", "--seed", str(CLEAN_SEED), "--months", str(CLEAN_MONTHS)]
    args += ["--size", CLEAN_SIZE]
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
    assert any(int(r["amount_cents"]) < 0 for r in batch["bank_transactions"])
    dup = pick(results, "duplicate_payment", "ap_payments")
    assert dup.severity == "warn"
    assert dup.failed_rows > 0


def test_documented_label_count_matches_the_duplicate_check(tmp_path):
    out = tmp_path / "batch"
    args = ["generate", "--seed", str(CLEAN_SEED), "--months", str(CLEAN_MONTHS)]
    args += ["--size", CLEAN_SIZE]
    assert main([*args, "--format", "csv", "--out", str(out)]) == 0
    doc = (ROOT / "docs" / "quality.md").read_text(encoding="utf-8")
    assert "`grep -c exact_duplicate_payment DIR/labels.csv`" in doc
    labels = (out / "labels.csv").read_text(encoding="utf-8").splitlines()
    exact_rows = [row for row in labels if "exact_duplicate_payment" in row]
    with (out / "ap_payments.csv").open("r", encoding="utf-8", newline="") as f:
        rows = list(read_table(f, "ap_payments"))
    results = run_checks({"ap_payments": rows})
    dup = pick(results, "duplicate_payment", "ap_payments")
    assert len(exact_rows) == dup.failed_rows == 1
    assert exact_rows[0].split(",")[1] == dup.sample_ids[0]
    for kind in ("near_duplicate_payment", "typo_duplicate_payment"):
        missed = [row.split(",")[1] for row in labels if kind in row]
        assert len(missed) == 1
        assert missed[0] not in dup.sample_ids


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
    for table, ids in expected.items():
        got = pick(results, "subledger_ties_to_entry", table)
        assert got.sample_ids == tuple(sorted(ids))[:SAMPLE_SIZE]


def test_every_parent_table_comes_before_its_child():
    for table, spec in TABLES.items():
        for target in spec.foreign_keys.values():
            parent = target.split(".")[0]
            assert parent != table
            assert ORDER.index(parent) < ORDER.index(table)
    assert set(ORDER) == set(TABLES)


def test_very_long_integer_is_a_failed_check_not_a_crash():
    huge = "9" * 5000
    rows = [line(1, "JE-1", debit=huge), line(2, "JE-1", credit=huge)]
    results = run_checks(ledger(rows))
    assert pick(results, "integer_cents_parse", "journal_lines").failed_rows == 2
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 0


def test_integer_width_edges():
    ok = "9" * 18
    bad = "9" * 19
    rows = [line(1, "JE-1", debit=ok), line(2, "JE-2", debit=bad)]
    result = pick(run_checks(ledger(rows)), "integer_cents_parse", "journal_lines")
    assert (result.failed_rows, result.sample_ids) == (1, ("JL-2",))


@pytest.mark.parametrize("cell", ["-0", "\u0663", "1.5", " 5", "5 ", "+5", "", "5\n"])
def test_odd_integer_cells_fail_parse(cell):
    rows = [line(1, "JE-1", debit=cell)]
    result = pick(run_checks(ledger(rows)), "integer_cents_parse", "journal_lines")
    assert result.failed_rows == (0 if cell == "-0" else 1)


def test_unparseable_cell_counts_as_zero_in_sums():
    rows = [line(1, "JE-1", debit=500), line(2, "JE-1", credit="x")]
    results = run_checks(ledger(rows))
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 1
    assert pick(results, "integer_cents_parse", "journal_lines").failed_rows == 1


def test_negative_credit_alone_is_flagged():
    rows = [line(1, "JE-1", debit=0), line(2, "JE-1", credit=-5)]
    results = run_checks(ledger(rows))
    assert pick(results, "amount_not_negative", "journal_lines").sample_ids == ("JL-2",)


def test_none_and_non_text_cells_raise_quality_error():
    bad = line(1, "JE-1")
    bad["memo"] = None
    with pytest.raises(
        QualityError, match=re.escape("journal_lines: column memo is not text")
    ):
        run_checks(ledger([bad]))
    short = line(1, "JE-1")
    del short["memo"]
    with pytest.raises(
        QualityError, match=re.escape("journal_lines: row has no column memo")
    ):
        run_checks(ledger([short]))


def test_long_keys_are_cut_in_samples():
    rows = [make("customers", customer_id="K" * 500)] * 2
    sample = pick(run_checks({"customers": rows}), "primary_key_unique", "customers")
    assert sample.sample_ids == ("K" * 80 + "...",)
    with pytest.raises(QualityError, match=re.escape("N" * 80 + ": unknown table")):
        run_checks({"N" * 500: []})


def test_sample_cap_and_eviction_through_run_checks():
    rows = [make("customers", customer_id=f"C-{n}") for n in range(9, 0, -1)]
    rows += [make("customers", customer_id=f"C-{n}") for n in range(1, 10)]
    rows += [make("customers", customer_id="C-9")]
    result = pick(run_checks({"customers": rows}), "primary_key_unique", "customers")
    assert result.failed_rows == 10
    assert result.sample_ids == ("C-1", "C-2", "C-3", "C-4", "C-5")


def test_composite_key_with_separator_does_not_collide():
    rows = [
        make("reconciling_items", month_end="a|b", ref_id="c"),
        make("reconciling_items", month_end="a", ref_id="b|c"),
    ]
    result = pick(
        run_checks({"reconciling_items": rows}),
        "primary_key_unique",
        "reconciling_items",
    )
    assert result.failed_rows == 0


def test_whitespace_primary_key_is_not_empty():
    rows = [make("customers", customer_id=" ")]
    result = pick(run_checks({"customers": rows}), "primary_key_not_null", "customers")
    assert result.failed_rows == 0


def test_regex_stays_fast_on_a_megabyte_cell():
    rows = [line(1, "JE-1", debit="9" * 10**6 + "x")]
    result = pick(run_checks(ledger(rows)), "integer_cents_parse", "journal_lines")
    assert result.failed_rows == 1


def test_severity_is_defined_for_every_check_name():
    names = {r.name for r in run_checks(full())}
    assert names == set(SEVERITY)


COUNT = st.integers(min_value=0, max_value=3)


@settings(max_examples=15, deadline=None)
@given(st.integers(min_value=0, max_value=10**6), COUNT, COUNT, COUNT, COUNT, COUNT)
def test_planted_counts_match_independent_checks(batch, seed, u, o, d, b, n):
    out, planted = plant(batch, seed, Counts(u, o, d, b, n))
    results = run_checks(out)
    lines = out["journal_lines"]
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == u
    assert u == len(unbalanced_entries(lines))
    fk = pick(results, "foreign_key_resolves", "journal_lines")
    assert fk.failed_rows == o == len(orphan_accounts(lines, out["chart_of_accounts"]))
    dup = pick(results, "primary_key_unique", "customers")
    assert dup.failed_rows == d == len(duplicate_keys(out["customers"], "customer_id"))
    assert pick(results, "period_format", "journal_lines").failed_rows == b
    assert b == len(bad_periods(lines))
    neg = pick(results, "amount_not_negative", "ap_invoices")
    assert (
        neg.failed_rows == n == len(negative_amounts(out["ap_invoices"], "invoice_id"))
    )
    assert neg.sample_ids == tuple(sorted(planted.negative_cents))
    assert two_sided_lines(lines) == []
    assert pick(results, "line_one_sided", "journal_lines").failed_rows == 0
    dated = [r for r in results if r.name == "date_parse"]
    assert len(dated) == 7
    assert all(r.failed_rows == 0 for r in dated)
    assert is_blocking(results) == bool(u + o + d + b + n)


REQUIRED_DATE_CELLS = (
    ("journal_lines", "posting_date"),
    ("ap_invoices", "invoice_date"),
    ("ap_invoices", "due_date"),
    ("ap_payments", "payment_date"),
    ("ar_invoices", "invoice_date"),
    ("ar_invoices", "due_date"),
    ("ar_receipts", "receipt_date"),
)
OPTIONAL_DATE_CELLS = (
    ("bank_transactions", "bank_date"),
    ("reconciling_items", "month_end"),
    ("reconciling_items", "gl_date"),
    ("reconciling_items", "bank_date"),
)
BAD_DATES = (
    "2025-02-30",
    "2025-13-01",
    "2025-1-5",
    "20250105",
    "2025-W01-1",
    "0000-01-01",
    " 2025-01-05",
    "2025-01-05\n",
    "2025-01-05T00:00:00",
    "\u0662\u0660\u0662\u0665-01-05",
    "x",
)


def test_the_two_lists_name_every_date_column():
    found = {
        (table, c.name)
        for table, spec in TABLES.items()
        for c in spec.columns
        if c.type == "date"
    }
    assert found == set(REQUIRED_DATE_CELLS) | set(OPTIONAL_DATE_CELLS)


@pytest.mark.parametrize(("table", "column"), REQUIRED_DATE_CELLS + OPTIONAL_DATE_CELLS)
@pytest.mark.parametrize("bad", BAD_DATES)
def test_invalid_date_blocks(table, column, bad):
    results = run_checks({table: [make(table, **{column: bad})]})
    found = pick(results, "date_parse", table)
    assert (found.severity, found.failed_rows) == ("error", 1)
    assert is_blocking([found])


@pytest.mark.parametrize(("table", "column"), REQUIRED_DATE_CELLS)
def test_empty_required_date_blocks(table, column):
    results = run_checks({table: [make(table, **{column: ""})]})
    assert pick(results, "date_parse", table).failed_rows == 1


@pytest.mark.parametrize(("table", "column"), OPTIONAL_DATE_CELLS)
def test_empty_optional_date_passes(table, column):
    results = run_checks({table: [make(table, **{column: ""})]})
    assert pick(results, "date_parse", table).failed_rows == 0


def test_a_row_with_two_bad_dates_counts_once():
    row = make("ap_invoices", invoice_id="API-1", invoice_date="x", due_date="")
    found = pick(run_checks({"ap_invoices": [row]}), "date_parse", "ap_invoices")
    assert (found.failed_rows, found.sample_ids) == (1, ("API-1",))


@pytest.mark.parametrize("good", ["2024-02-29", "0001-01-01", "9999-12-31"])
def test_real_dates_pass(good):
    row = make("journal_lines", posting_date=good)
    found = pick(run_checks(ledger([row])), "date_parse", "journal_lines")
    assert found.failed_rows == 0


DATE_LIKE = st.one_of(
    st.text(max_size=12),
    st.from_regex(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fullmatch=True),
    st.dates().map(lambda d: d.isoformat()),
    st.just(""),
)


@given(st.sampled_from(REQUIRED_DATE_CELLS + OPTIONAL_DATE_CELLS), DATE_LIKE)
def test_gate_and_transform_agree_on_every_date_cell(where, text):
    table, column = where
    row = make(table, **{column: text})
    found = pick(run_checks({table: [row]}), "date_parse", table)
    empty_ok = text == "" and where in OPTIONAL_DATE_CELLS
    assert (found.failed_rows == 0) == (empty_ok or real_date(text))
    try:
        cast_row(table, row)
    except TransformError:
        assert found.failed_rows == 1
    else:
        assert found.failed_rows == 0


@pytest.mark.parametrize(
    ("debit", "credit", "failed"),
    [
        ("1", "1", 1),
        ("500", "200", 1),
        ("1", "0", 0),
        ("0", "1", 0),
        ("0", "0", 0),
        ("-1", "1", 0),
        ("1", "-1", 0),
        ("x", "1", 0),
        ("1", "", 0),
    ],
)
def test_line_with_debit_and_credit_above_zero(debit, credit, failed):
    rows = [line(1, "JE-1", debit=debit, credit=credit)]
    found = pick(run_checks(ledger(rows)), "line_one_sided", "journal_lines")
    assert (found.severity, found.failed_rows) == ("error", failed)


def test_balanced_entry_of_two_sided_lines_is_blocked():
    rows = [line(1, "JE-1", 100, 100)]
    results = run_checks(ledger(rows))
    assert pick(results, "entry_balanced", "journal_lines").failed_rows == 0
    assert is_blocking(results)


AMOUNT = st.integers(min_value=-3, max_value=3)


@given(st.lists(st.tuples(AMOUNT, AMOUNT), max_size=12))
def test_two_sided_lines_match_the_independent_check(amounts):
    rows = [line(n, "JE-1", d, c) for n, (d, c) in enumerate(amounts)]
    found = pick(run_checks(ledger(rows)), "line_one_sided", "journal_lines")
    assert found.failed_rows == len(two_sided_lines(rows))


def test_period_and_posting_month_are_not_compared(batch):
    other = [r for r in batch["journal_lines"] if r["period"] != r["posting_date"][:7]]
    assert len(other) == 22
    assert not is_blocking(run_checks(batch))
    row = line(1, "JE-1", posting_date="2025-03-05", period="2025-01")
    results = run_checks(ledger([row]))
    assert not any(r.failed_rows for r in results if r.table == "journal_lines")


def test_quality_doc_lists_every_check_with_its_severity():
    doc = (ROOT / "docs" / "quality.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| `([a-z_]+)` \| (error|warn) \|", doc, re.MULTILINE)
    assert len(rows) == len(SEVERITY)
    assert dict(rows) == dict(SEVERITY)
    spec = (ROOT / "docs" / "spec.md").read_text(encoding="utf-8")
    for name in SEVERITY:
        assert f"`{name}`" in spec, name
