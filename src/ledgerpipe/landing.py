import csv
from collections.abc import Iterator
from typing import TextIO

from ledgerpipe.schema import columns


class LandingError(ValueError):
    pass


def read_table(stream: TextIO, table: str) -> Iterator[dict[str, str]]:
    try:
        expected = columns(table)
    except KeyError:
        raise LandingError(f"{table}: unknown table") from None
    reader = csv.reader(stream, strict=True)
    try:
        header = next(reader, None)
        if header is None:
            raise LandingError(f"{table} line 1: empty file, header missing")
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
    missing = [name for name in expected if name not in header]
    extra = [name for name in header if name not in expected]
    if missing or extra:
        return f"header mismatch, missing {missing}, extra {extra}"
    return "header columns are in the wrong order"
