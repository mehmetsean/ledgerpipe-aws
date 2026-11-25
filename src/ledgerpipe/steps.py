from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ledgerpipe.manifest import BATCH_ID
from ledgerpipe.schema import TABLES


class StepError(ValueError):
    pass


def _check(table: str, batch_id: str) -> None:
    if table not in TABLES:
        raise StepError(f"unknown table {table[:80]!r}")
    if not BATCH_ID.fullmatch(batch_id):
        raise StepError(f"batch_id {batch_id[:80]!r} must match [a-z0-9-]{{1,40}}")


def bronze_key(table: str, batch_id: str) -> str:
    _check(table, batch_id)
    return f"bronze/{table}/batch_id={batch_id}/{table}.csv"


def silver_prefix(table: str, batch_id: str) -> str:
    _check(table, batch_id)
    return f"silver/{table}/batch_id={batch_id}/"


def gold_files(sql_dir: Path) -> list[str]:
    if not sql_dir.is_dir():
        raise StepError(f"{str(sql_dir)[:80]!r} is not a folder")
    return sorted(path.name for path in sql_dir.glob("*.sql"))


class RunFailed(StepError):
    pass


def quality_branch(result: Mapping[str, Any]) -> str:
    if result.get("passed") is True:
        return "copy_to_bronze"
    return "report_rejected"


def fail(reason: str) -> None:
    raise RunFailed(f"run stopped: {reason[:80]}")
