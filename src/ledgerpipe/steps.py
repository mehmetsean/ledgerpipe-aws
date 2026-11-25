import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ledgerpipe.handlers import quality_gate, run_report
from ledgerpipe.manifest import BATCH_ID
from ledgerpipe.schema import TABLES

BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")


class StepError(ValueError):
    pass


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise StepError(f"value {repr(value)[:80]} must be text")
    return value


def _check_batch(batch_id: str) -> None:
    if not BATCH_ID.fullmatch(_text(batch_id)):
        raise StepError(f"batch_id {batch_id[:80]!r} must match [a-z0-9-]{{1,40}}")


def _check(table: str, batch_id: str) -> None:
    if table not in TABLES:
        raise StepError(f"unknown table {table[:80]!r}")
    _check_batch(batch_id)


def check_event(event: Mapping[str, Any], buckets: tuple[str, ...]) -> None:
    _check_batch(event.get("batch_id", ""))
    for name in buckets:
        value = _text(event.get(name, ""))
        if not BUCKET.fullmatch(value):
            raise StepError(
                f"{name} {value[:80]!r} must match [a-z0-9][a-z0-9-]{{1,61}}[a-z0-9]"
            )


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


def run_quality_gate(event: Mapping[str, Any]) -> quality_gate.QualityResult:
    check_event(event, ("landing_bucket", "report_bucket"))
    return quality_gate.handler(event, None)


def run_report_handler(event: Mapping[str, Any]) -> run_report.ReportResult:
    check_event(event, ("report_bucket",))
    return run_report.handler(event, None)
