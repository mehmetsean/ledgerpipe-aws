import json
import os
from collections.abc import Mapping
from typing import Any, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.manifest import BATCH_ID

LIMIT = 80
MISSING_CODES = ("404", "NoSuchKey", "NotFound")


class HandlerError(ValueError):
    pass


class RunEvent(TypedDict):
    batch_id: str
    landing_bucket: str
    report_bucket: str


class QualityCounts(TypedDict):
    checks: int
    blocking: int
    warnings: int


def shown(value: object) -> str:
    return repr(value)[:LIMIT]


def need_mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise HandlerError(f"{name} must be an object")
    return value


def text_field(data: Mapping[str, Any], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise HandlerError(f"{name} is missing or not text")
    return value


def check_batch_id(value: str) -> str:
    if not BATCH_ID.fullmatch(value):
        raise HandlerError(f"batch_id {shown(value)} must match [a-z0-9-]{{1,40}}")
    return value


def put_json(s3: Any, bucket: str, key: str, data: Mapping[str, Any]) -> None:
    body = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")


def is_missing(error: Any) -> bool:
    code = error.response.get("Error", {}).get("Code")
    return bool(code in MISSING_CODES)


def check_bucket(name: str, value: str, variable: str) -> str:
    wanted = os.environ.get(variable, "")
    if not wanted:
        raise HandlerError(f"environment variable {variable} is not set")
    if value != wanted:
        raise HandlerError(f"{name} {shown(value)} is not the configured bucket")
    return value


def aws_failure(error: ClientError) -> HandlerError:
    info = error.response.get("Error", {})
    code = str(info.get("Code", "Unknown"))[:40]
    return HandlerError(f"AWS call {error.operation_name} failed: {code}")


def check_run_event(event: Mapping[str, Any]) -> RunEvent:
    data = need_mapping(event, "event")
    found: RunEvent = {
        "batch_id": check_batch_id(text_field(data, "batch_id")),
        "landing_bucket": check_bucket(
            "landing_bucket", text_field(data, "landing_bucket"), "LANDING_BUCKET"
        ),
        "report_bucket": check_bucket(
            "report_bucket", text_field(data, "report_bucket"), "LAKE_BUCKET"
        ),
    }
    if found["landing_bucket"] == found["report_bucket"]:
        raise HandlerError("landing_bucket and report_bucket must be different buckets")
    return found


def list_keys(s3: Any, bucket: str, prefix: str) -> list[str]:
    keys: list[str] = []
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    for page in pages:
        for item in page.get("Contents", []):
            keys.append(item["Key"])
    return keys
