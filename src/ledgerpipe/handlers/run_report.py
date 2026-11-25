from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, TypedDict

from botocore.exceptions import ClientError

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


class ReportEvent(TypedDict):
    batch_id: str
    status: Literal["succeeded", "rejected", "failed"]
    report_bucket: str
    started_at: str
    finished_at: str
    counts: QualityCounts | None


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
    return {
        "batch_id": check_batch_id(text_field(data, "batch_id")),
        "status": status,
        "report_bucket": check_bucket(
            "report_bucket", text_field(data, "report_bucket"), "LAKE_BUCKET"
        ),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "counts": _counts(data, status),
    }


def handler(event: Mapping[str, Any], context: object) -> ReportResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> ReportResult:
    want = _event(event)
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
            "label": "Synthetic data. Decision support only.",
        },
    )
    return {"batch_id": want["batch_id"], "report_key": key, "seconds": seconds}
