import re

import pyarrow.parquet as pq
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bench_helpers import ROOT, bytes_scanned, common, run
from ledgerpipe.schema import TABLES

GOLD = ROOT / "sql" / "gold"


def view_sql(view: str) -> str:
    text = (GOLD / next(p.name for p in GOLD.glob(f"*_{view}.sql"))).read_text(
        encoding="utf-8"
    )
    for parent in set(re.findall(r"ledger_gold\.(\w+)", text)) - {view}:
        text += view_sql(parent)
    return text


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    base = tmp_path_factory.mktemp("bytes")
    csv_dir = common.generate("small", 4, base / "csv")
    silver = base / "silver"
    bytes_scanned.write_silver(csv_dir, silver)
    return csv_dir, silver


def test_view_list_matches_the_sql_files():
    names = {re.sub(r"^\d+_", "", p.stem) for p in GOLD.glob("*.sql")}
    assert len(names) == 7
    assert set(bytes_scanned.VIEWS) == names


def test_tables_of_each_view_match_the_sql():
    for view, tables in bytes_scanned.VIEWS.items():
        found = set(re.findall(r"ledger_silver\.(\w+)", view_sql(view)))
        assert found, view
        assert set(tables) == found, view


def test_every_listed_column_is_real_and_used_in_the_sql():
    checked = 0
    for view, tables in bytes_scanned.VIEWS.items():
        sql = view_sql(view)
        for table, wanted in tables.items():
            names = [c.name for c in TABLES[table].columns]
            for column in wanted:
                assert column in names
                assert re.search(rf"\b{column}\b", sql), (view, column)
                checked += 1
    assert checked > 30


def test_csv_bytes_is_the_sum_of_whole_files(tmp_path):
    sizes = {"chart_of_accounts": 5, "journal_lines": 70}
    for table, size in sizes.items():
        (tmp_path / f"{table}.csv").write_bytes(b"x" * size)
    assert bytes_scanned.csv_bytes(tmp_path, "fct_trial_balance_monthly") == 75
    assert bytes_scanned.csv_bytes(tmp_path, "dim_account") == 5


def test_period_column_costs_nothing_and_periods_are_sorted(data):
    _, silver = data
    found = bytes_scanned.periods(silver)
    assert found == sorted(found)
    assert len(found) == 4
    path = silver / "journal_lines" / f"period={found[0]}" / "part-0.parquet"
    assert bytes_scanned.column_bytes(path, ("period",)) == 0
    assert bytes_scanned.column_bytes(path, ("debit_cents",)) > 0
    assert bytes_scanned.column_bytes(path, ()) == 0


def test_one_period_bytes_add_up_to_all_periods(data):
    _, silver = data
    view = "fct_trial_balance_monthly"
    wanted = bytes_scanned.VIEWS[view]["chart_of_accounts"]
    account = bytes_scanned.column_bytes(
        silver / "chart_of_accounts" / "part-0.parquet", wanted
    )
    every = bytes_scanned.parquet_bytes(silver, view)
    parts = [
        bytes_scanned.parquet_bytes(silver, view, p) - account
        for p in bytes_scanned.periods(silver)
    ]
    assert len(parts) == 4
    assert all(part > 0 for part in parts)
    assert sum(parts) + account == every


def test_missing_period_reads_only_unpartitioned_tables(data):
    _, silver = data
    view = "fct_trial_balance_monthly"
    wanted = bytes_scanned.VIEWS[view]["chart_of_accounts"]
    account = bytes_scanned.column_bytes(
        silver / "chart_of_accounts" / "part-0.parquet", wanted
    )
    assert bytes_scanned.parquet_bytes(silver, view, "1999-01") == account


def test_bytes_rows_cover_every_view_and_order_the_sizes(data):
    csv_dir, silver = data
    rows = bytes_scanned.bytes_rows(csv_dir, silver)
    assert [r[0] for r in rows] == list(bytes_scanned.VIEWS)
    for _view, csv_size, columns, one in rows:
        assert csv_size > 0 and columns > 0 and one > 0
        assert one <= columns
    big = [r for r in rows if r[0] == "fct_gl_line"][0]
    assert big[3] < big[2] < big[1]


@settings(max_examples=25)
@given(st.sets(st.sampled_from([c.name for c in TABLES["journal_lines"].columns])))
def test_column_bytes_adds_over_disjoint_columns(data, chosen):
    _, silver = data
    first = bytes_scanned.periods(silver)[0]
    path = silver / "journal_lines" / f"period={first}" / "part-0.parquet"
    names = sorted(chosen)
    split = len(names) // 2
    total = bytes_scanned.column_bytes(path, tuple(names))
    left = bytes_scanned.column_bytes(path, tuple(names[:split]))
    right = bytes_scanned.column_bytes(path, tuple(names[split:]))
    assert left + right == total


def test_column_bytes_of_every_column_is_the_sum_of_all_chunks(data):
    _, silver = data
    path = silver / "chart_of_accounts" / "part-0.parquet"
    meta = pq.read_metadata(path)
    chunks = meta.row_group(0).num_columns
    assert chunks == 5
    everything = tuple(c.name for c in TABLES["chart_of_accounts"].columns)
    summed = sum(meta.row_group(0).column(i).total_compressed_size for i in range(5))
    assert bytes_scanned.column_bytes(path, everything) == summed
    assert summed > 0


def test_ratio_has_one_decimal():
    assert run.ratio(10, 4) == "2.5x"
    assert run.ratio(1, 3) == "0.3x"
    assert run.ratio(478, 707) == "0.7x"
