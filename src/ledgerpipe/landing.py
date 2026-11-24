import csv
from collections import Counter
from collections.abc import Iterator
from typing import TextIO

from ledgerpipe.schema import columns

LIMIT = 80
LISTED = 10
BOM = "﻿"


class LandingError(ValueError):
    pass


def _short(value: str) -> str:
    if len(value) <= LIMIT:
        return value
    return value[:LIMIT] + "..."


def _listed(names: list[str]) -> str:
    shown = [_short(name) for name in names[:LISTED]]
    if len(names) > LISTED:
        return f"{shown} and {len(names) - LISTED} more"
    return str(shown)


def read_table(stream: TextIO, table: str) -> Iterator[dict[str, str]]:
    try:
        expected = columns(table)
    except KeyError:
        raise LandingError(f"{_short(table)}: unknown table") from None
    return _rows(stream, table, expected)


def _rows(stream: TextIO, table: str, expected: list[str]) -> Iterator[dict[str, str]]:
    reader = csv.reader(stream, strict=True)
    try:
        header = next(reader, None)
        if header is None:
            raise LandingError(f"{table} line 1: empty file, header missing")
        if header and header[0].startswith(BOM):
            raise LandingError(f"{table} line 1: file starts with a byte order mark")
        if header != expected:
            raise LandingError(f"{table} line 1: {_header_problem(header, expected)}")
        for row in reader:
            if len(row) != len(expected):
                raise LandingError(
                    f"{table} line {reader.line_num}: "
                    f"expected {len(expected)} fields, got {len(row)}"
                )
            yield dict(zip(expected, row, strict=True))
    except csv.Error as err:
        raise LandingError(f"{table} line {reader.line_num}: csv error: {err}") from err
    except UnicodeDecodeError as err:
        raise LandingError(f"{table}: input is not valid UTF-8: {err.reason}") from err


def _header_problem(header: list[str], expected: list[str]) -> str:
    counts = Counter(header)
    repeated = [name for name, count in counts.items() if count > 1]
    if repeated:
        return f"duplicate header names {_listed(repeated)}"
    missing = [name for name in expected if name not in header]
    extra = [name for name in header if name not in expected]
    if missing or extra:
        return f"header mismatch, missing {_listed(missing)}, extra {_listed(extra)}"
    return "header columns are in the wrong order"
