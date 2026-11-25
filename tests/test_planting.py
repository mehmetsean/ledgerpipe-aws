import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledger_checks import (
    bad_periods,
    duplicate_keys,
    negative_amounts,
    orphan_accounts,
    unbalanced_entries,
)
from ledgerpipe.planting import BAD_PERIOD, ORPHAN_ACCOUNT, Counts, PlantingError, plant


@st.composite
def clean_tables(draw):
    entries = draw(st.integers(min_value=6, max_value=12))
    lines = []
    for e in range(entries):
        amount = draw(st.integers(min_value=1, max_value=10**9))
        extra = draw(st.integers(min_value=0, max_value=2))
        parts = [amount] + [1] * extra
        debits = parts + [0]
        credits = [0] * len(parts) + [amount + extra]
        for n, (d, c) in enumerate(zip(debits, credits), start=1):
            lines.append(
                {
                    "line_id": f"JL-{e}-{n}",
                    "je_id": f"JE-{e}",
                    "debit_cents": str(d),
                    "credit_cents": str(c),
                    "account_id": "1000",
                    "period": "2025-01",
                }
            )
    return {
        "journal_lines": lines,
        "chart_of_accounts": [{"account_id": "1000"}],
        "customers": [{"customer_id": f"C-{i}"} for i in range(4)],
        "ap_invoices": [
            {"invoice_id": f"API-{i}", "amount_cents": str(100 + i)} for i in range(4)
        ],
    }


def small_counts():
    n = st.integers(min_value=0, max_value=3)
    return st.builds(Counts, n, n, n, n, n)


def found(tables):
    return Counts(
        len(unbalanced_entries(tables["journal_lines"])),
        len(orphan_accounts(tables["journal_lines"], tables["chart_of_accounts"])),
        len(duplicate_keys(tables["customers"], "customer_id")),
        len(bad_periods(tables["journal_lines"])),
        len(negative_amounts(tables["ap_invoices"], "invoice_id")),
    )


@given(clean_tables(), st.integers(), small_counts())
def test_exact_counts_per_check(tables, seed, counts):
    assert found(tables) == Counts(0, 0, 0, 0, 0)
    out, planted = plant(tables, seed, counts)
    assert found(out) == counts
    lines = out["journal_lines"]
    assert list(planted.unbalanced) == unbalanced_entries(lines)
    assert list(planted.orphan_fk) == orphan_accounts(lines, out["chart_of_accounts"])
    assert list(planted.bad_period) == bad_periods(lines)
    assert list(planted.duplicate_pk) == duplicate_keys(out["customers"], "customer_id")
    assert list(planted.negative_cents) == negative_amounts(
        out["ap_invoices"], "invoice_id"
    )


@given(clean_tables(), st.integers())
def test_unbalanced_entry_is_off_by_one_cent(tables, seed):
    out, planted = plant(tables, seed, Counts(1, 0, 0, 0, 0))
    je_id = planted.unbalanced[0]
    rows = [r for r in out["journal_lines"] if r["je_id"] == je_id]
    net = sum(int(r["debit_cents"]) - int(r["credit_cents"]) for r in rows)
    assert net == 1
    assert planted.orphan_fk == planted.bad_period == ()


@given(clean_tables(), st.integers(), small_counts())
def test_input_is_not_changed_and_seed_is_repeatable(tables, seed, counts):
    before = repr(tables)
    first = plant(tables, seed, counts)
    assert repr(tables) == before
    assert plant(tables, seed, counts) == first


@given(clean_tables(), st.integers())
def test_row_counts_change_only_for_duplicates(tables, seed):
    out, _ = plant(tables, seed, Counts(2, 2, 2, 2, 2))
    assert len(out["journal_lines"]) == len(tables["journal_lines"])
    assert len(out["ap_invoices"]) == len(tables["ap_invoices"])
    assert len(out["customers"]) == len(tables["customers"]) + 2


def tiny():
    amounts = [("5", "0"), ("0", "5"), ("3", "0"), ("0", "3")]
    lines = [
        {
            "line_id": f"L{i}",
            "je_id": "JE-1",
            "debit_cents": d,
            "credit_cents": c,
            "account_id": "1000",
            "period": "2025-01",
        }
        for i, (d, c) in enumerate(amounts)
    ]
    return {
        "journal_lines": lines,
        "chart_of_accounts": [{"account_id": "1000"}],
        "customers": [{"customer_id": "C-1"}],
        "ap_invoices": [{"invoice_id": "A-1", "amount_cents": "7"}],
    }


def test_hand_derived_tiny_batch():
    out, planted = plant(tiny(), 1, Counts(1, 0, 1, 0, 1))
    assert out["journal_lines"][0]["debit_cents"] == "6"
    assert [r["debit_cents"] for r in out["journal_lines"]] == ["6", "0", "3", "0"]
    assert out["customers"] == [{"customer_id": "C-1"}, {"customer_id": "C-1"}]
    assert out["ap_invoices"] == [{"invoice_id": "A-1", "amount_cents": "-7"}]
    assert planted.unbalanced == ("JE-1",)
    assert planted.duplicate_pk == ("C-1",)
    assert planted.negative_cents == ("A-1",)


def test_orphan_and_period_use_the_named_values():
    out, planted = plant(tiny(), 1, Counts(0, 1, 0, 1, 0))
    assert planted.orphan_fk != planted.bad_period
    by_id = {r["line_id"]: r for r in out["journal_lines"]}
    assert by_id[planted.orphan_fk[0]]["account_id"] == ORPHAN_ACCOUNT
    assert by_id[planted.bad_period[0]]["period"] == BAD_PERIOD


def test_zero_counts_change_nothing():
    out, planted = plant(tiny(), 3, Counts(0, 0, 0, 0, 0))
    assert out == tiny()
    assert planted.unbalanced == planted.negative_cents == ()


@pytest.mark.parametrize("name", ["journal_lines", "customers", "ap_invoices"])
def test_missing_table(name):
    tables = tiny()
    del tables[name]
    with pytest.raises(PlantingError, match=re.escape(f"{name}: table is missing")):
        plant(tables, 1)


def test_not_enough_entries():
    with pytest.raises(
        PlantingError, match=re.escape("unbalanced: need 2, only 1 candidates")
    ):
        plant(tiny(), 1, Counts(2, 0, 0, 0, 0))


def test_not_enough_lines_for_orphan_and_period():
    with pytest.raises(
        PlantingError,
        match=re.escape("orphan_fk and bad_period: need 4, only 3 candidates"),
    ):
        plant(tiny(), 1, Counts(1, 2, 0, 2, 0))


def test_not_enough_customers():
    with pytest.raises(
        PlantingError, match=re.escape("duplicate_pk: need 2, only 1 candidates")
    ):
        plant(tiny(), 1, Counts(0, 0, 2, 0, 0))


def test_zero_amount_invoices_are_not_candidates():
    tables = tiny()
    tables["ap_invoices"][0]["amount_cents"] = "0"
    with pytest.raises(
        PlantingError, match=re.escape("negative_cents: need 1, only 0 candidates")
    ):
        plant(tables, 1)


def test_negative_count():
    with pytest.raises(
        PlantingError, match=re.escape("unbalanced: count must not be negative")
    ):
        plant(tiny(), 1, Counts(-1, 0, 0, 0, 0))


def test_negative_line_count():
    with pytest.raises(
        PlantingError,
        match=re.escape("orphan_fk and bad_period: count must not be negative"),
    ):
        plant(tiny(), 1, Counts(0, -1, 0, 1, 0))


def test_source_with_orphan_account_is_refused():
    tables = tiny()
    tables["journal_lines"][0]["account_id"] = ORPHAN_ACCOUNT
    with pytest.raises(
        PlantingError,
        match=re.escape("journal_lines: source already has the orphan account"),
    ):
        plant(tables, 1)


def test_bad_debit_text():
    tables = tiny()
    tables["journal_lines"][0]["debit_cents"] = "x"
    with pytest.raises(
        PlantingError, match=re.escape("journal_lines: bad debit_cents in a source row")
    ):
        plant(tables, 1)


def test_missing_amount_column():
    tables = tiny()
    del tables["ap_invoices"][0]["amount_cents"]
    with pytest.raises(
        PlantingError, match=re.escape("ap_invoices: bad amount_cents in a source row")
    ):
        plant(tables, 1)


def test_unbalance_never_makes_a_line_two_sided():
    tables = tiny()
    tables["journal_lines"].reverse()
    out, planted = plant(tables, 1, Counts(1, 0, 0, 0, 0))
    assert planted.unbalanced == ("JE-1",)
    amounts = [(r["debit_cents"], r["credit_cents"]) for r in out["journal_lines"]]
    assert amounts == [("0", "3"), ("4", "0"), ("0", "5"), ("5", "0")]


def test_entry_without_a_zero_credit_line_is_not_a_candidate():
    tables = tiny()
    for row in tables["journal_lines"]:
        row["credit_cents"] = "1"
    with pytest.raises(
        PlantingError, match=re.escape("unbalanced: need 1, only 0 candidates")
    ):
        plant(tables, 1, Counts(1, 0, 0, 0, 0))


def test_bad_credit_text():
    tables = tiny()
    tables["journal_lines"][0]["credit_cents"] = "x"
    with pytest.raises(
        PlantingError,
        match=re.escape("journal_lines: bad credit_cents in a source row"),
    ):
        plant(tables, 1)
