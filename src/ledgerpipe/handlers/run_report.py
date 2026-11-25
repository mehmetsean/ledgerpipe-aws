from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.cost import (
    DEFAULT_PRICES_PATH,
    NUMBER_TEXT,
    CostError,
    RunUsage,
    as_dict,
    estimate,
    load_prices,
)
from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import (
    HandlerError,
    QualityCounts,
    aws_failure,
    check_batch_id,
    check_bucket,
    need_mapping,
    put_json,
    shown,
    text_field,
)

STATUSES = ("succeeded", "rejected", "failed")
COUNT_NAMES = ("checks", "blocking", "warnings")
MAX_COUNT = 10**9
CHECK_KEYS = ("name", "table", "severity", "failed_rows", "sample_ids")
SEVERITIES = ("error", "warn")
MAX_CHECKS = 1000
MAX_SAMPLES = 20
MAX_TEXT = 200
MAX_ERROR = 200
USAGE_NUMBERS = ("lambda_gb_seconds", "glue_dpu_seconds", "glue_capacity_dpu")
USAGE_COUNTS = ("lambda_requests", "sfn_transitions", "s3_puts", "s3_gets")
USAGE_KEYS = USAGE_NUMBERS + USAGE_COUNTS + ("athena_bytes",)
PRICES_PATH = DEFAULT_PRICES_PATH


class CheckRow(TypedDict):
    name: str
    table: str
    severity: str
    failed_rows: int
    sample_ids: list[str]


class ReportEvent(TypedDict):
    batch_id: str
    status: Literal["succeeded", "rejected", "failed"]
    report_bucket: str
    started_at: str
    finished_at: str
    counts: QualityCounts | None
    checks: NotRequired[list[CheckRow] | None]


class ReportResult(TypedDict):
    batch_id: str
    report_key: str
    seconds: float


def _time(data: Mapping[str, Any], name: str) -> datetime:
    text = text_field(data, name)
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise HandlerError(f"{name} {shown(text)} is not an ISO time") from None
    if value.tzinfo is None:
        raise HandlerError(f"{name} {shown(text)} has no time zone")
    return value


def _counts(data: Mapping[str, Any], status: str) -> QualityCounts | None:
    if status == "failed" and data.get("counts") is None:
        return None
    raw = need_mapping(data.get("counts"), "counts")
    found: dict[str, int] = {}
    for name in COUNT_NAMES:
        value = raw.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise HandlerError(f"counts.{name} must be an integer")
        if value < 0 or value > MAX_COUNT:
            raise HandlerError(f"counts.{name} must be from 0 to {MAX_COUNT}")
        found[name] = value
    return {
        "checks": found["checks"],
        "blocking": found["blocking"],
        "warnings": found["warnings"],
    }


def _short(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise HandlerError(f"{where} must be text")
    if len(value) > MAX_TEXT:
        raise HandlerError(f"{where} must be at most {MAX_TEXT} characters")
    return value


def _check(item: object, where: str) -> CheckRow:
    raw = need_mapping(item, where)
    if set(raw) != set(CHECK_KEYS):
        raise HandlerError(f"{where} must have exactly the keys {CHECK_KEYS}")
    severity = raw["severity"]
    if not isinstance(severity, str) or severity not in SEVERITIES:
        raise HandlerError(f"{where}.severity must be 'error' or 'warn'")
    failed = raw["failed_rows"]
    if isinstance(failed, bool) or not isinstance(failed, int):
        raise HandlerError(f"{where}.failed_rows must be an integer")
    if failed < 0 or failed > MAX_COUNT:
        raise HandlerError(f"{where}.failed_rows must be from 0 to {MAX_COUNT}")
    samples = raw["sample_ids"]
    if not isinstance(samples, list):
        raise HandlerError(f"{where}.sample_ids must be a list")
    if len(samples) > MAX_SAMPLES:
        raise HandlerError(f"{where}.sample_ids must have at most {MAX_SAMPLES} items")
    return {
        "name": _short(raw["name"], f"{where}.name"),
        "table": _short(raw["table"], f"{where}.table"),
        "severity": severity,
        "failed_rows": failed,
        "sample_ids": [
            _short(value, f"{where}.sample_ids[{index}]")
            for index, value in enumerate(samples)
        ],
    }


def _checks(
    data: Mapping[str, Any], counts: QualityCounts | None
) -> list[CheckRow] | None:
    raw = data.get("checks")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise HandlerError("checks must be a list")
    if len(raw) > MAX_CHECKS:
        raise HandlerError(f"checks must have at most {MAX_CHECKS} items")
    if counts is not None and counts["checks"] != len(raw):
        raise HandlerError(
            f"counts.checks is {counts['checks']} but checks has {len(raw)} items"
        )
    return [_check(item, f"checks[{index}]") for index, item in enumerate(raw)]


def _usage(data: Mapping[str, Any]) -> RunUsage | None:
    if data.get("usage") is None:
        return None
    raw = need_mapping(data["usage"], "usage")
    for name in raw:
        if name not in USAGE_KEYS:
            raise HandlerError(f"usage has the unknown key {shown(name)}")
    values: dict[str, Any] = {name: raw.get(name) for name in USAGE_KEYS}
    for name in USAGE_NUMBERS:
        text = values[name]
        if not isinstance(text, str) or not NUMBER_TEXT.fullmatch(text):
            raise HandlerError(f"usage.{name} must be plain digit text")
        values[name] = Decimal(text)
    try:
        return RunUsage(**values)
    except CostError as error:
        raise HandlerError(f"usage.{error}") from None


def _cost(usage: RunUsage | None) -> dict[str, Any] | None:
    if usage is None:
        return None
    try:
        return as_dict(estimate(usage, load_prices(PRICES_PATH)))
    except CostError as error:
        raise HandlerError(f"cost estimate failed: {str(error)[:MAX_ERROR]}") from None


def _status(data: Mapping[str, Any]) -> Literal["succeeded", "rejected", "failed"]:
    value = data.get("status")
    if value == "succeeded":
        return "succeeded"
    if value == "rejected":
        return "rejected"
    if value == "failed":
        return "failed"
    raise HandlerError(f"status {shown(value)} must be one of {STATUSES}")


def _event(event: Mapping[str, Any]) -> ReportEvent:
    data = need_mapping(event, "event")
    started = _time(data, "started_at")
    finished = _time(data, "finished_at")
    if finished < started:
        raise HandlerError("finished_at is before started_at")
    status = _status(data)
    counts = _counts(data, status)
    return {
        "batch_id": check_batch_id(text_field(data, "batch_id")),
        "status": status,
        "report_bucket": check_bucket(
            "report_bucket", text_field(data, "report_bucket"), "LAKE_BUCKET"
        ),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "counts": counts,
        "checks": _checks(data, counts),
    }


def handler(event: Mapping[str, Any], context: object) -> ReportResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> ReportResult:
    want = _event(event)
    cost = _cost(_usage(need_mapping(event, "event")))
    started = datetime.fromisoformat(want["started_at"])
    finished = datetime.fromisoformat(want["finished_at"])
    seconds = (finished - started).total_seconds()
    key = f"runs/{want['batch_id']}/report.json"
    put_json(
        get_client("s3"),
        want["report_bucket"],
        key,
        {
            "batch_id": want["batch_id"],
            "status": want["status"],
            "started_at": want["started_at"],
            "finished_at": want["finished_at"],
            "seconds": seconds,
            "counts": want["counts"],
            "checks": want["checks"],
            "cost": cost,
            "label": "Synthetic data. Decision support only.",
        },
    )
    return {"batch_id": want["batch_id"], "report_key": key, "seconds": seconds}
