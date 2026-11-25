import io
from collections.abc import Iterator, Mapping
from dataclasses import asdict
from typing import Any, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import (
    HandlerError,
    QualityCounts,
    aws_failure,
    check_batch_id,
    check_bucket,
    put_json,
    text_field,
)
from ledgerpipe.landing import LandingError, read_table
from ledgerpipe.quality import CheckResult, is_blocking, run_checks
from ledgerpipe.schema import TABLES

MAX_ERROR = 200


class QualityEvent(TypedDict):
    batch_id: str
    landing_bucket: str
    report_bucket: str


class QualityResult(TypedDict):
    batch_id: str
    passed: bool
    counts: QualityCounts
    report_key: str
    rejected_prefix: str
    error: str


def _keys(s3: Any, bucket: str, prefix: str) -> list[str]:
    keys: list[str] = []
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    for page in pages:
        for item in page.get("Contents", []):
            keys.append(item["Key"])
    return keys


def _rows(s3: Any, bucket: str, key: str, table: str) -> Iterator[dict[str, str]]:
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    stream = io.TextIOWrapper(body, encoding="utf-8", newline="")
    try:
        yield from read_table(stream, table)
    finally:
        stream.close()


def _tables(
    s3: Any, bucket: str, prefix: str, keys: list[str]
) -> dict[str, Iterator[dict[str, str]]]:
    found = {}
    for table in TABLES:
        key = f"{prefix}{table}.csv"
        if key in keys:
            found[table] = _rows(s3, bucket, key, table)
    return found


def _counts(results: list[CheckResult], error: str) -> QualityCounts:
    failed = [r for r in results if r.failed_rows > 0]
    return {
        "checks": len(results),
        "blocking": sum(1 for r in failed if r.severity == "error") + bool(error),
        "warnings": sum(1 for r in failed if r.severity == "warn"),
    }


def _reject(s3: Any, bucket: str, batch_id: str, prefix: str, keys: list[str]) -> str:
    target = f"rejected/{batch_id}/"
    wanted = {target + key[len(prefix) :] for key in keys}
    for key in keys:
        s3.copy_object(
            Bucket=bucket,
            Key=target + key[len(prefix) :],
            CopySource={"Bucket": bucket, "Key": key},
        )
    for old in _keys(s3, bucket, target):
        if old not in wanted:
            s3.delete_object(Bucket=bucket, Key=old)
    return target


def _event(event: Mapping[str, Any]) -> QualityEvent:
    if not isinstance(event, Mapping):
        raise HandlerError("event must be an object")
    return {
        "batch_id": check_batch_id(text_field(event, "batch_id")),
        "landing_bucket": check_bucket(
            "landing_bucket", text_field(event, "landing_bucket"), "LANDING_BUCKET"
        ),
        "report_bucket": check_bucket(
            "report_bucket", text_field(event, "report_bucket"), "LAKE_BUCKET"
        ),
    }


def handler(event: Mapping[str, Any], context: object) -> QualityResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> QualityResult:
    want = _event(event)
    batch_id = want["batch_id"]
    bucket = want["landing_bucket"]
    s3 = get_client("s3")
    prefix = f"batches/{batch_id}/"
    keys = _keys(s3, bucket, prefix)
    results: list[CheckResult] = []
    error = ""
    try:
        results = run_checks(_tables(s3, bucket, prefix, keys))
    except LandingError as problem:
        error = str(problem)[:MAX_ERROR]
    passed = not error and not is_blocking(results)
    report_key = f"runs/{batch_id}/quality.json"
    put_json(
        s3,
        want["report_bucket"],
        report_key,
        {
            "batch_id": batch_id,
            "passed": passed,
            "error": error,
            "results": [asdict(r) for r in results],
        },
    )
    rejected = "" if passed else _reject(s3, bucket, batch_id, prefix, keys)
    return {
        "batch_id": batch_id,
        "passed": passed,
        "counts": _counts(results, error),
        "report_key": report_key,
        "rejected_prefix": rejected,
        "error": error,
    }
