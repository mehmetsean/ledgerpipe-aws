import re
import tempfile
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerpipe.schema import TABLES, columns
from ledgerpipe.transform import REQUIRED, TransformError, cast_row, write_parquet

TEXT = st.text(alphabet=st.characters(blacklist_categories=["Cs"]), max_size=20)
INTS = st.integers(min_value=-(2**63), max_value=2**63 - 1).map(str)
DATES = st.dates(min_value=date(1, 1, 1), max_value=date(9999, 12, 31)).map(
    lambda d: d.isoformat()
)


def cell(name: str, kind: str) -> st.SearchStrategy[str]:
    if kind == "string":
        return TEXT
    base = INTS if kind == "integer" else DATES
    if name in REQUIRED:
        return base
    return st.one_of(base, st.just(""))


def row_for(table: str) -> st.SearchStrategy[dict[str, str]]:
    return st.fixed_dictionaries(
        {c.name: cell(c.name, c.type) for c in TABLES[table].columns}
    )


def back_to_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def read_back(path: Path) -> list[dict[str, str]]:
    data = pq.read_table(path).to_pylist()
    return [{k: back_to_text(v) for k, v in row.items()} for row in data]


def clean_row(table: str, **changes: str) -> dict[str, str]:
    row = {}
    for col in TABLES[table].columns:
        row[col.name] = {"string": "x", "integer": "1", "date": "2025-01-31"}[col.type]
    row.update(changes)
    return row


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_round_trip_unpartitioned(data):
    table = data.draw(st.sampled_from(sorted(TABLES)))
    rows = data.draw(st.lists(row_for(table), max_size=6))
    with tempfile.TemporaryDirectory() as tmp:
        paths = write_parquet(table, rows, Path(tmp))
        assert len(paths) == 1
        assert read_back(paths[0]) == rows


PERIODS = st.from_regex(r"[0-9]{4}-[0-9]{2}", fullmatch=True)


@settings(max_examples=40, deadline=None)
@given(st.data())
def test_round_trip_partitioned(data):
    table = "journal_lines"
    rows = data.draw(st.lists(row_for(table), min_size=1, max_size=8))
    for row in rows:
        row["period"] = data.draw(PERIODS)
    with tempfile.TemporaryDirectory() as tmp:
        paths = write_parquet(table, rows, Path(tmp), partition_by="period")
        back = []
        for path in paths:
            period = path.parent.name.removeprefix("period=")
            for row in read_back(path):
                assert "period" not in row
                back.append({**row, "period": period})
        key = lambda r: sorted(r.items())  # noqa: E731
        assert sorted(back, key=key) == sorted(rows, key=key)
        assert len({p.parent for p in paths}) == len(set(r["period"] for r in rows))


def test_cast_row_types():
    row = clean_row(
        "journal_lines", line_no="3", debit_cents="-5", posting_date="2025-02-28"
    )
    out = cast_row("journal_lines", row)
    assert out["line_no"] == 3
    assert out["debit_cents"] == -5
    assert out["line_no"] == 3
    empty = cast_row("vendors", clean_row("vendors", terms_days=""))
    assert empty["terms_days"] is None
    assert out["posting_date"] == date(2025, 2, 28)
    assert out["memo"] == "x"
    assert list(out) == columns("journal_lines")


def test_empty_string_stays_text():
    row = clean_row("journal_lines", memo="")
    assert cast_row("journal_lines", row)["memo"] == ""


def test_integer_limits():
    top = clean_row("journal_lines", debit_cents=str(2**63 - 1))
    low = clean_row("journal_lines", debit_cents=str(-(2**63)))
    assert cast_row("journal_lines", top)["debit_cents"] == 2**63 - 1
    assert cast_row("journal_lines", low)["debit_cents"] == -(2**63)
    over = clean_row("journal_lines", debit_cents=str(2**63))
    msg = "journal_lines.debit_cents: integer out of range '9223372036854775808'"
    with pytest.raises(TransformError, match=re.escape(msg)):
        cast_row("journal_lines", over)


@pytest.mark.parametrize("bad", ["1.5", "abc", " 1", "1_0", "+1", "-", "9" * 20])
def test_bad_integer(bad):
    row = clean_row("journal_lines", debit_cents=bad)
    msg = f"journal_lines.debit_cents: bad integer {bad!r}"
    with pytest.raises(TransformError, match=re.escape(msg)):
        cast_row("journal_lines", row)


@pytest.mark.parametrize(
    "bad", ["2025-1-01", "20250101", "2025-02-30", "x", "2025-13-01"]
)
def test_bad_date(bad):
    row = clean_row("journal_lines", posting_date=bad)
    msg = f"journal_lines.posting_date: bad date {bad!r}"
    with pytest.raises(TransformError, match=re.escape(msg)):
        cast_row("journal_lines", row)


def test_long_value_is_cut():
    row = clean_row("journal_lines", debit_cents="x" * 200)
    with pytest.raises(TransformError, match=re.escape("x" * 80 + "...'")):
        cast_row("journal_lines", row)


def test_non_text_cell():
    row: dict = clean_row("journal_lines")
    row["debit_cents"] = None
    msg = "journal_lines.debit_cents: value is not text"
    with pytest.raises(TransformError, match=re.escape(msg)):
        cast_row("journal_lines", row)


def test_missing_and_extra_columns():
    row = clean_row("vendors")
    del row["category"]
    with pytest.raises(
        TransformError, match=re.escape("vendors: missing columns ['category']")
    ):
        cast_row("vendors", row)
    row = clean_row("vendors", color="red")
    with pytest.raises(
        TransformError, match=re.escape("vendors: extra columns ['color']")
    ):
        cast_row("vendors", row)


def test_unknown_table():
    with pytest.raises(TransformError, match=re.escape("nope: unknown table")):
        cast_row("nope", {})
    with pytest.raises(TransformError, match=re.escape("nope: unknown table")):
        write_parquet("nope", [], Path("x"))


def test_unknown_partition_column(tmp_path):
    msg = "vendors: unknown partition column zone"
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("vendors", [], tmp_path, partition_by="zone")


@pytest.mark.parametrize("bad", ["", "a/b", "x y", "é", "a" * 65])
def test_bad_partition_value(tmp_path, bad):
    row = clean_row("journal_lines", period=bad)
    msg = f"journal_lines.period: bad partition value {bad!r}"
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("journal_lines", [row], tmp_path, partition_by="period")


def test_empty_input(tmp_path):
    paths = write_parquet("vendors", [], tmp_path / "a")
    assert len(paths) == 1
    assert pq.read_table(paths[0]).num_rows == 0
    assert pq.read_table(paths[0]).schema.names == columns("vendors")
    assert write_parquet("journal_lines", [], tmp_path / "b", "period") == []


def test_file_schema_and_layout(tmp_path):
    rows = [
        clean_row("journal_lines", period="2025-01"),
        clean_row("journal_lines", period="2025-02"),
        clean_row("journal_lines", period="2025-01"),
    ]
    paths = write_parquet("journal_lines", rows, tmp_path, partition_by="period")
    names = [str(p.relative_to(tmp_path)) for p in paths]
    assert names == [
        "period=2025-01/part-0.parquet",
        "period=2025-02/part-0.parquet",
    ]
    table = pq.read_table(paths[0])
    assert table.num_rows == 2
    assert table.schema.field("debit_cents").type == pa.int64()
    assert table.schema.field("posting_date").type == pa.date32()
    assert table.schema.field("memo").type == pa.string()
    assert "period" not in table.schema.names


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("journal_lines", "debit_cents"),
        ("journal_lines", "credit_cents"),
        ("ap_invoices", "amount_cents"),
        ("ar_receipts", "amount_cents"),
        ("journal_lines", "posting_date"),
        ("ap_invoices", "invoice_date"),
        ("ap_invoices", "due_date"),
        ("ar_invoices", "due_date"),
        ("ap_payments", "payment_date"),
        ("ar_receipts", "receipt_date"),
    ],
)
def test_empty_required_cell(table, column):
    row = clean_row(table, **{column: ""})
    msg = f"{table}.{column}: empty value not allowed"
    with pytest.raises(TransformError, match=re.escape(msg)):
        cast_row(table, row)


def test_none_partition_value(tmp_path):
    row = clean_row("journal_lines", line_no="")
    msg = "journal_lines.line_no: bad partition value ''"
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("journal_lines", [row], tmp_path, partition_by="line_no")


def test_integer_partition_value(tmp_path):
    row = clean_row("journal_lines", line_no="7")
    paths = write_parquet("journal_lines", [row], tmp_path, partition_by="line_no")
    assert paths[0].parent.name == "line_no=7"


def test_case_folded_partition_values(tmp_path):
    rows = [
        clean_row("journal_lines", period="2025-AB"),
        clean_row("journal_lines", period="2025-ab"),
    ]
    msg = (
        "journal_lines.period: partition values differ only by case "
        "'2025-AB' and '2025-ab'"
    )
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("journal_lines", rows, tmp_path, partition_by="period")
    assert list(tmp_path.rglob("*.parquet")) == []


def test_output_folder_with_files(tmp_path):
    row = clean_row("vendors")
    write_parquet("vendors", [row], tmp_path)
    msg = "vendors: output folder already has files"
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("vendors", [row], tmp_path)
    assert len(list(tmp_path.rglob("*.parquet"))) == 1


def test_empty_output_folder_is_fine(tmp_path):
    (tmp_path / "sub").mkdir()
    assert len(write_parquet("vendors", [clean_row("vendors")], tmp_path)) == 1


def test_output_path_is_a_file(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("x", encoding="utf-8")
    msg = "vendors: output path is a file"
    with pytest.raises(TransformError, match=re.escape(msg)):
        write_parquet("vendors", [clean_row("vendors")], target)
