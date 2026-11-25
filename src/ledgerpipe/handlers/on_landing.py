import hashlib
import json
import os
import re
from collections.abc import Mapping
from typing import Any, Literal, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.checksum import ChecksumError, sha256_hex
from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import (
    HandlerError,
    aws_failure,
    check_batch_id,
    check_bucket,
    is_missing,
    need_mapping,
    shown,
    text_field,
)
from ledgerpipe.manifest import (
    BatchManifest,
    ManifestError,
    missing_files,
    parse_manifest,
)

MAX_MANIFEST = 1_000_000
KEY = re.compile(r"batches/([^/]+)/manifest\.json")
DETAIL_TYPE = "Object Created"


class BucketDetail(TypedDict):
    name: str


class ObjectDetail(TypedDict):
    key: str


class LandingDetail(TypedDict):
    bucket: BucketDetail
    object: ObjectDetail


class LandingEvent(TypedDict):
    source: str
    detail: LandingDetail


class LandingResult(TypedDict):
    status: Literal["started", "duplicate", "incomplete"]
    batch_id: str
    execution_name: str
    execution_arn: str
    problems: list[str]


def _location(event: Mapping[str, Any]) -> tuple[str, str]:
    data = need_mapping(event, "event")
    if data.get("detail-type") != DETAIL_TYPE:
        raise HandlerError(f"detail-type must be {DETAIL_TYPE!r}")
    detail = need_mapping(data.get("detail"), "detail")
    bucket = text_field(need_mapping(detail.get("bucket"), "detail.bucket"), "name")
    key = text_field(need_mapping(detail.get("object"), "detail.object"), "key")
    return bucket, key


def _batch_id(key: str) -> str:
    found = KEY.fullmatch(key)
    if not found:
        raise HandlerError(f"key {shown(key)} is not batches/<batch_id>/manifest.json")
    return check_batch_id(found.group(1))


def _read_manifest(s3: Any, bucket: str, key: str) -> bytes:
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    except ClientError as error:
        if is_missing(error):
            raise HandlerError(f"manifest {shown(key)} not found") from None
        raise
    raw: bytes = body.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise HandlerError(f"manifest is larger than {MAX_MANIFEST} bytes")
    return raw


def _parse(raw: bytes, batch_id: str) -> BatchManifest:
    try:
        return parse_manifest(raw.decode("utf-8"), batch_id)
    except UnicodeDecodeError:
        raise HandlerError("manifest is not valid UTF-8") from None
    except ManifestError as error:
        raise HandlerError(str(error)) from None


def _present(s3: Any, bucket: str, manifest: BatchManifest) -> dict[str, str]:
    present: dict[str, str] = {}
    for name in manifest.files:
        key = f"batches/{manifest.batch_id}/{name}"
        try:
            head = s3.head_object(Bucket=bucket, Key=key, ChecksumMode="ENABLED")
        except ClientError as error:
            if is_missing(error):
                continue
            raise
        try:
            present[name] = sha256_hex(head)
        except ChecksumError:
            continue
    return present


def execution_name(batch_id: str, raw: bytes) -> str:
    return f"batch-{batch_id}-{hashlib.sha256(raw).hexdigest()[:12]}"


def _exists(sfn: Any, machine_arn: str, name: str) -> bool:
    arn = machine_arn.replace(":stateMachine:", ":execution:") + ":" + name
    try:
        sfn.describe_execution(executionArn=arn)
    except sfn.exceptions.ExecutionDoesNotExist:
        return False
    return True


def _result(
    status: Literal["started", "duplicate", "incomplete"],
    batch_id: str,
    name: str = "",
    arn: str = "",
    problems: list[str] | None = None,
) -> LandingResult:
    return {
        "status": status,
        "batch_id": batch_id,
        "execution_name": name,
        "execution_arn": arn,
        "problems": problems or [],
    }


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise HandlerError(f"environment variable {name} is not set")
    return value


def handler(event: Mapping[str, Any], context: object) -> LandingResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> LandingResult:
    bucket, key = _location(event)
    check_bucket("landing bucket", bucket, "LANDING_BUCKET")
    batch_id = _batch_id(key)
    arn = _env("STATE_MACHINE_ARN")
    lake = _env("LAKE_BUCKET")
    s3 = get_client("s3")
    raw = _read_manifest(s3, bucket, key)
    manifest = _parse(raw, batch_id)
    problems = missing_files(manifest, _present(s3, bucket, manifest))
    if problems:
        return _result("incomplete", batch_id, problems=problems)
    name = execution_name(batch_id, raw)
    sfn = get_client("stepfunctions")
    if _exists(sfn, arn, name):
        return _result("duplicate", batch_id, name)
    start = {"batch_id": batch_id, "landing_bucket": bucket, "report_bucket": lake}
    try:
        started = sfn.start_execution(
            stateMachineArn=arn, name=name, input=json.dumps(start)
        )
    except sfn.exceptions.ExecutionAlreadyExists:
        return _result("duplicate", batch_id, name)
    return _result("started", batch_id, name, started["executionArn"])
