from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb

from ledgerpipe.transform import write_parquet

GOLD_DIR = Path(__file__).resolve().parent.parent / "sql" / "gold"
Rows = Mapping[str, Sequence[Mapping[str, str]]]


def gold_files() -> list[Path]:
    return sorted(GOLD_DIR.glob("*.sql"))


def build(tables: Rows, out_dir: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        config={
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    )
    con.execute("CREATE SCHEMA ledger_silver")
    con.execute("CREATE SCHEMA ledger_gold")
    for name, rows in tables.items():
        folder = out_dir / name
        if name == "journal_lines":
            write_parquet(name, rows, folder, partition_by="period")
            source = (
                f"read_parquet('{folder}/*/*.parquet', hive_partitioning = true, "
                "hive_types = {'period': 'VARCHAR'})"
            )
        else:
            write_parquet(name, rows, folder)
            source = f"read_parquet('{folder}/*.parquet')"
        con.execute(f"CREATE VIEW ledger_silver.{name} AS SELECT * FROM {source}")
    for path in gold_files():
        con.execute(path.read_text(encoding="utf-8"))
    return con


def fetch(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return con.execute(sql).fetchall()
