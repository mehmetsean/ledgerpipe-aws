import csv
import io
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerpipe.landing import LandingError, read_table
from ledgerpipe.schema import TABLES, columns

VENDORS = columns("vendors")
HEADER = ",".join(VENDORS)


def text_stream(text):
    return io.StringIO(text, newline="")


def binary_stream(data):
    return io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", newline="")


def test_reads_rows_as_dicts():
    stream = text_stream(f"{HEADER}\nV1,Acme,parts,30\nV2,Bolt,tools,45\n")
    rows = list(read_table(stream, "vendors"))
    assert rows == [
        {
            "vendor_id": "V1",
            "vendor_name": "Acme",
            "category": "parts",
            "terms_days": "30",
        },
        {
            "vendor_id": "V2",
            "vendor_name": "Bolt",
            "category": "tools",
            "terms_days": "45",
        },
    ]


def test_header_only_gives_no_rows():
    assert list(read_table(text_stream(HEADER + "\n"), "vendors")) == []


def test_unknown_table_raises_on_call():
    with pytest.raises(LandingError, match=re.escape("nope: unknown table")):
        read_table(text_stream(""), "nope")


def test_unknown_table_name_is_cut():
    message = "n" * 80 + "...: unknown table"
    with pytest.raises(LandingError, match=re.escape(message)):
        read_table(text_stream(""), "n" * 200)


def test_byte_order_mark():
    stream = text_stream("\ufeff" + HEADER + "\nV1,Acme,parts,30\n")
    message = "vendors line 1: file starts with a byte order mark"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_byte_order_mark_from_binary_stream():
    stream = binary_stream(b"\xef\xbb\xbf" + HEADER.encode() + b"\n")
    message = "vendors line 1: file starts with a byte order mark"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_duplicate_header_names_same_length():
    names = ["vendor_id", "vendor_id", "category", "terms_days"]
    message = "vendors line 1: duplicate header names ['vendor_id']"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(text_stream(",".join(names) + "\n"), "vendors"))


def test_duplicate_header_names_extra_column():
    stream = text_stream(HEADER + ",terms_days\n")
    message = "vendors line 1: duplicate header names ['terms_days']"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_field_over_csv_limit():
    big = "x" * (csv.field_size_limit() + 1)
    stream = text_stream(f"{HEADER}\nV1,{big},parts,30\n")
    message = "vendors line 2: csv error: field larger than field limit (131072)"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_header_names_listed_are_capped():
    names = [f"c{i}" for i in range(25)]
    stream = text_stream(",".join(names) + "\n")
    shown = [f"c{i}" for i in range(10)]
    message = (
        f"vendors line 1: header mismatch, missing {VENDORS}, extra {shown} and 15 more"
    )
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_long_header_name_is_cut():
    stream = text_stream("y" * 200 + "\n")
    extra = "['" + "y" * 80 + "...']"
    message = f"vendors line 1: header mismatch, missing {VENDORS}, extra {extra}"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_empty_file():
    message = "vendors line 1: empty file, header missing"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(text_stream(""), "vendors"))


def test_missing_column():
    stream = text_stream("vendor_id,vendor_name,category\nV1,Acme,parts\n")
    message = "vendors line 1: header mismatch, missing ['terms_days'], extra []"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_extra_column():
    stream = text_stream(HEADER + ",color\nV1,Acme,parts,30,red\n")
    message = "vendors line 1: header mismatch, missing [], extra ['color']"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_wrong_order():
    names = ["vendor_name", "vendor_id", "category", "terms_days"]
    stream = text_stream(",".join(names) + "\n")
    message = "vendors line 1: header columns are in the wrong order"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_short_row_names_line():
    stream = text_stream(f"{HEADER}\nV1,Acme,parts,30\nV2,Bolt\n")
    message = "vendors line 3: expected 4 fields, got 2"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_long_row():
    stream = text_stream(f"{HEADER}\nV1,Acme,parts,30,extra\n")
    message = "vendors line 2: expected 4 fields, got 5"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_blank_line_is_a_short_row():
    stream = text_stream(f"{HEADER}\n\nV1,Acme,parts,30\n")
    message = "vendors line 2: expected 4 fields, got 0"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_csv_error_unterminated_quote():
    stream = text_stream(f'{HEADER}\nV1,"Acme,parts,30\n')
    message = "vendors line 2: csv error: unexpected end of data"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_csv_error_quote_inside_field():
    stream = text_stream(f'{HEADER}\nV1,"Ac"me,parts,30\n')
    message = "vendors line 2: csv error: ',' expected after '\"'"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_bad_utf8_from_binary_stream():
    stream = binary_stream(HEADER.encode() + b"\nV1,Ac\xffme,parts,30\n")
    message = "vendors: input is not valid UTF-8: invalid start byte"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_bad_utf8_in_header():
    stream = binary_stream(b"vendor_id,\xff\n")
    message = "vendors: input is not valid UTF-8: invalid start byte"
    with pytest.raises(LandingError, match=re.escape(message)):
        list(read_table(stream, "vendors"))


def test_rows_before_error_are_still_yielded():
    stream = text_stream(f"{HEADER}\nV1,Acme,parts,30\nV2\n")
    reader = read_table(stream, "vendors")
    assert next(reader)["vendor_id"] == "V1"
    with pytest.raises(LandingError, match=re.escape("vendors line 3:")):
        next(reader)


field_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=20,
)


@given(rows=st.lists(st.lists(field_text, min_size=4, max_size=4), max_size=8))
def test_round_trip_any_field_text(rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(VENDORS)
    writer.writerows(rows)
    buffer.seek(0)
    got = [list(r.values()) for r in read_table(buffer, "vendors")]
    assert got == rows


@given(data=st.binary(max_size=200))
def test_random_bytes_raise_only_landing_error(data):
    try:
        rows = list(read_table(binary_stream(data), "vendors"))
    except LandingError:
        return
    assert data.startswith(HEADER.encode())
    assert all(list(row) == VENDORS for row in rows)


@given(text=st.text(max_size=200))
def test_random_text_raises_only_landing_error(text):
    try:
        rows = list(read_table(text_stream(text), "vendors"))
    except LandingError:
        return
    assert text.startswith(HEADER)
    assert all(list(row) == VENDORS for row in rows)
    assert all(isinstance(v, str) for row in rows for v in row.values())


@given(
    rows=st.lists(st.lists(field_text, min_size=0, max_size=6), min_size=1, max_size=5),
    drop=st.booleans(),
)
def test_wrong_shape_after_good_header_raises_only_landing_error(rows, drop):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(VENDORS[1:] if drop else VENDORS)
    writer.writerows(rows)
    buffer.seek(0)
    if drop or any(len(r) != 4 for r in rows):
        with pytest.raises(LandingError, match=re.escape("vendors line ")):
            list(read_table(buffer, "vendors"))
    else:
        got = [list(r.values()) for r in read_table(buffer, "vendors")]
        assert got == rows


@given(table=st.sampled_from(sorted(TABLES)), cut=st.integers(0, 4))
def test_header_missing_any_column_fails(table, cut):
    names = columns(table)
    short = names[: len(names) - 1 - cut % (len(names) - 1)]
    with pytest.raises(
        LandingError, match=re.escape(f"{table} line 1: header mismatch")
    ):
        list(read_table(text_stream(",".join(short) + "\n"), table))
