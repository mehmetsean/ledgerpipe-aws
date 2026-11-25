from collections.abc import Mapping
from typing import Any, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import (
    HandlerError,
    aws_failure,
    check_run_event,
    is_missing,
)
from ledgerpipe.schema import TABLES
from ledgerpipe.steps import bronze_key


class CopyResult(TypedDict):
    batch_id: str
    keys: list[str]


def _check_sources(s3: Any, bucket: str, batch_id: str) -> None:
    for table in TABLES:
        key = f"batches/{batch_id}/{table}.csv"
        try:
            s3.head_object(Bucket=bucket, Key=key)
        except ClientError as error:
            if is_missing(error):
                raise HandlerError(f"landing file {key} is missing") from None
            raise


def handler(event: Mapping[str, Any], context: object) -> CopyResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> CopyResult:
    want = check_run_event(event)
    batch_id = want["batch_id"]
    s3 = get_client("s3")
    _check_sources(s3, want["landing_bucket"], batch_id)
    keys = []
    for table in TABLES:
        key = bronze_key(table, batch_id)
        s3.copy_object(
            Bucket=want["report_bucket"],
            Key=key,
            CopySource={
                "Bucket": want["landing_bucket"],
                "Key": f"batches/{batch_id}/{table}.csv",
            },
        )
        keys.append(key)
    return {"batch_id": batch_id, "keys": keys}
