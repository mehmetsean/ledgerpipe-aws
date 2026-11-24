import hashlib

import pytest
from synthbiz.cli import main

from ledger_checks import (
    bad_periods,
    duplicate_keys,
    negative_amounts,
    orphan_accounts,
    unbalanced_entries,
)
from ledgerpipe.landing import read_table
from ledgerpipe.manifest import missing_files, parse_manifest
from ledgerpipe.planting import Counts, plant
from ledgerpipe.schema import TABLES


@pytest.fixture(scope="module")
def batch(tmp_path_factory):
    out = tmp_path_factory.mktemp("real") / "batch"
    args = ["generate", "--seed", "1", "--months", "2", "--size", "small"]
    assert main([*args, "--format", "csv", "--out", str(out)]) == 0
    return out


def test_all_tables_read_with_expected_row_counts(batch):
    for table in TABLES:
        path = batch / f"{table}.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(read_table(handle, table))
        data = path.read_bytes()
        assert b'"' not in data
        assert data.endswith(b"\n")
        expected = data.count(b"\n") - 1
        assert len(rows) > 0
        assert len(rows) == expected


def test_manifest_matches_files_on_disk(batch):
    text = (batch / "manifest.json").read_text(encoding="utf-8")
    m = parse_manifest(text, "seed-1-small")
    assert len(m.files) > len(TABLES)
    present = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in batch.iterdir()
        if p.name != "manifest.json"
    }
    assert missing_files(m, present) == []
    first = sorted(present)[0]
    del present[first]
    assert missing_files(m, present) == [first]


def load(batch):
    tables = {}
    for table in TABLES:
        with (batch / f"{table}.csv").open("r", encoding="utf-8", newline="") as f:
            tables[table] = list(read_table(f, table))
    return tables


def test_planted_counts_on_real_output(batch):
    tables = load(batch)
    lines = tables["journal_lines"]
    accounts = tables["chart_of_accounts"]
    assert unbalanced_entries(lines) == []
    assert orphan_accounts(lines, accounts) == []
    assert bad_periods(lines) == []
    assert duplicate_keys(tables["customers"], "customer_id") == []
    assert negative_amounts(tables["ap_invoices"], "invoice_id") == []
    counts = Counts(2, 3, 1, 2, 2)
    out, planted = plant(tables, 42, counts)
    lines = out["journal_lines"]
    assert len(unbalanced_entries(lines)) == 2
    assert len(orphan_accounts(lines, out["chart_of_accounts"])) == 3
    assert len(duplicate_keys(out["customers"], "customer_id")) == 1
    assert len(bad_periods(lines)) == 2
    assert len(negative_amounts(out["ap_invoices"], "invoice_id")) == 2
    assert list(planted.unbalanced) == unbalanced_entries(lines)
