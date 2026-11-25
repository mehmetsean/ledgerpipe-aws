from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ledgerpipe.schema import TABLES, Column

LIMIT = 80
INT_MIN = -(2**63)
INT_MAX = 2**63 - 1
INT_TEXT = re.compile(r"-?[0-9]{1,19}")
DATE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
PART_TEXT = re.compile(r"[A-Za-z0-9._-]{1,64}")
REQUIRED = {
    "debit_cents",
    "credit_cents",
    "amount_cents",
    "posting_date",
    "invoice_date",
    "due_date",
    "payment_date",
    "receipt_date",
}
ARROW_TYPES = {"string": pa.string(), "integer": pa.int64(), "date": pa.date32()}


class TransformError(ValueError):
    pass


def _short(value: str) -> str:
    if len(value) <= LIMIT:
        return value
    return value[:LIMIT] + "..."


def _table(table: str) -> tuple[Column, ...]:
    if table not in TABLES:
        raise TransformError(f"{_short(table)}: unknown table")
    return TABLES[table].columns


def _cast_cell(table: str, col: Column, raw: object) -> object:
    where = f"{table}.{col.name}"
    if not isinstance(raw, str):
        raise TransformError(f"{where}: value is not text")
    if col.type == "string":
        return raw
    if raw == "":
        if col.name in REQUIRED:
            raise TransformError(f"{where}: empty value not allowed")
        return None
    if col.type == "integer":
        if not INT_TEXT.fullmatch(raw):
            raise TransformError(f"{where}: bad integer {_short(raw)!r}")
        number = int(raw)
        if not INT_MIN <= number <= INT_MAX:
            raise TransformError(f"{where}: integer out of range {_short(raw)!r}")
        return number
    if not DATE_TEXT.fullmatch(raw):
        raise TransformError(f"{where}: bad date {_short(raw)!r}")
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise TransformError(f"{where}: bad date {_short(raw)!r}") from None


def cast_row(table: str, row: Mapping[str, str]) -> dict[str, object]:
    cols = _table(table)
    names = {c.name for c in cols}
    missing = sorted(names - set(row))
    extra = sorted(set(row) - names)
    if missing:
        raise TransformError(f"{table}: missing columns {missing}")
    if extra:
        raise TransformError(f"{table}: extra columns {extra}")
    return {c.name: _cast_cell(table, c, row[c.name]) for c in cols}


def _arrow_schema(cols: Iterable[Column]) -> pa.Schema:
    return pa.schema([(c.name, ARROW_TYPES[c.type]) for c in cols])


def write_parquet(
    table: str,
    rows: Iterable[Mapping[str, str]],
    out_dir: Path,
    partition_by: str | None = None,
) -> list[Path]:
    cols = _table(table)
    if partition_by is not None and partition_by not in {c.name for c in cols}:
        raise TransformError(
            f"{table}: unknown partition column {_short(partition_by)}"
        )
    if out_dir.is_file():
        raise TransformError(f"{table}: output path is a file")
    if out_dir.exists() and any(p.is_file() for p in out_dir.rglob("*")):
        raise TransformError(f"{table}: output folder already has files")
    groups: dict[str, list[dict[str, object]]] = {}
    seen: dict[str, str] = {}
    if partition_by is None:
        groups[""] = []
    for row in rows:
        cast = cast_row(table, row)
        key = ""
        if partition_by is not None:
            value = cast.pop(partition_by)
            key = "" if value is None else str(value)
            if not PART_TEXT.fullmatch(key):
                raise TransformError(
                    f"{table}.{partition_by}: bad partition value {_short(key)!r}"
                )
        if seen.setdefault(key.lower(), key) != key:
            raise TransformError(
                f"{table}.{partition_by}: partition values differ only by case "
                f"{_short(seen[key.lower()])!r} and {_short(key)!r}"
            )
        groups.setdefault(key, []).append(cast)
    kept = [c for c in cols if c.name != partition_by]
    schema = _arrow_schema(kept)
    paths = []
    for key in sorted(groups):
        folder = out_dir
        if partition_by is not None:
            folder = out_dir / f"{partition_by}={key}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "part-0.parquet"
        pq.write_table(pa.Table.from_pylist(groups[key], schema=schema), path)
        paths.append(path)
    return paths
