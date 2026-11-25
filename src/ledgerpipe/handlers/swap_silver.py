import re
from collections.abc import Mapping
from typing import Any, TypedDict

from botocore.exceptions import ClientError

from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import (
    HandlerError,
    aws_failure,
    check_run_event,
    list_keys,
    shown,
)
from ledgerpipe.schema import TABLES
from ledgerpipe.steps import silver_prefix

DATABASE = "ledger_silver"
PARTITIONED = "journal_lines"
BATCH_LIMIT = 100
TABLE_FIELDS = (
    "Name",
    "Description",
    "Owner",
    "Retention",
    "StorageDescriptor",
    "PartitionKeys",
    "TableType",
    "Parameters",
)
TAGS = {"TagSet": [{"Key": "superseded", "Value": "true"}]}

Call = tuple[str, dict[str, Any]]


class SwapResult(TypedDict):
    batch_id: str
    previous: dict[str, list[str]]
    tagged: int


def _slash(location: str) -> str:
    return location if location.endswith("/") else location + "/"


def _old_key(lake: str, table: str, location: str) -> str:
    start = f"s3://{lake}/silver/{table}/"
    place = _slash(location)
    if not place.startswith(start):
        raise HandlerError(f"location {shown(location)} is not under {start}")
    return place[len(f"s3://{lake}/") :]


def _periods(keys: list[str], prefix: str) -> list[str]:
    found = set()
    for key in keys:
        match = re.fullmatch(re.escape(prefix) + r"period=([^/]+)/.+", key)
        if match:
            found.add(match.group(1))
    return sorted(found)


def _check_new_data(s3: Any, lake: str, table: str, prefix: str) -> list[str]:
    keys = list_keys(s3, lake, prefix)
    if not keys:
        raise HandlerError(f"silver prefix {prefix} has no files")
    if table != PARTITIONED:
        return []
    periods = _periods(keys, prefix)
    if not periods:
        raise HandlerError(f"silver prefix {prefix} has no period folders")
    return periods


def _plain_calls(found: Mapping[str, Any], new: str) -> tuple[list[Call], list[str]]:
    old = found["StorageDescriptor"]["Location"]
    if _slash(old) == new:
        return [], []
    table = {name: found[name] for name in TABLE_FIELDS if name in found}
    table["StorageDescriptor"] = {**found["StorageDescriptor"], "Location": new}
    return [("update_table", {"DatabaseName": DATABASE, "TableInput": table})], [old]


def _existing(glue: Any, table: str) -> dict[str, Any]:
    pages = glue.get_paginator("get_partitions").paginate(
        DatabaseName=DATABASE, TableName=table
    )
    found = {}
    for page in pages:
        for part in page["Partitions"]:
            found[part["Values"][0]] = part
    return found


def _chunks(name: str, table: str, key: str, items: list[Any]) -> list[Call]:
    calls = []
    for start in range(0, len(items), BATCH_LIMIT):
        part = items[start : start + BATCH_LIMIT]
        calls.append((name, {"DatabaseName": DATABASE, "TableName": table, key: part}))
    return calls


def _partition_calls(
    glue: Any, found: Mapping[str, Any], prefix: str, lake: str, periods: list[str]
) -> tuple[list[Call], list[str]]:
    existing = _existing(glue, PARTITIONED)
    creates: list[Any] = []
    updates: list[Any] = []
    old: list[str] = []
    for period in periods:
        new = f"s3://{lake}/{prefix}period={period}/"
        if period not in existing:
            sd = {**found["StorageDescriptor"], "Location": new}
            creates.append({"Values": [period], "StorageDescriptor": sd})
            continue
        sd = existing[period]["StorageDescriptor"]
        if _slash(sd["Location"]) == new:
            continue
        old.append(sd["Location"])
        entry = {"Values": [period], "StorageDescriptor": {**sd, "Location": new}}
        updates.append({"PartitionValueList": [period], "PartitionInput": entry})
    calls = _chunks(
        "batch_create_partition", PARTITIONED, "PartitionInputList", creates
    )
    calls += _chunks("batch_update_partition", PARTITIONED, "Entries", updates)
    return calls, old


def _apply(glue: Any, calls: list[Call]) -> None:
    for name, args in calls:
        result = getattr(glue, name)(**args)
        errors = result.get("Errors", [])
        if errors:
            raise HandlerError(f"Glue {name} failed for {len(errors)} partitions")


def _tag(s3: Any, lake: str, table: str, old: list[str], new_prefix: str) -> int:
    count = 0
    for location in old:
        start = _old_key(lake, table, location)
        if new_prefix.startswith(start) or start.startswith(new_prefix):
            continue
        for key in list_keys(s3, lake, start):
            s3.put_object_tagging(Bucket=lake, Key=key, Tagging=TAGS)
            count += 1
    return count


def handler(event: Mapping[str, Any], context: object) -> SwapResult:
    try:
        return _run(event)
    except ClientError as error:
        raise aws_failure(error) from None


def _run(event: Mapping[str, Any]) -> SwapResult:
    want = check_run_event(event)
    batch_id = want["batch_id"]
    lake = want["report_bucket"]
    s3 = get_client("s3")
    glue = get_client("glue")
    prefixes = {table: silver_prefix(table, batch_id) for table in TABLES}
    periods = {
        table: _check_new_data(s3, lake, table, prefix)
        for table, prefix in prefixes.items()
    }
    plans: list[tuple[str, list[Call], list[str]]] = []
    for table, prefix in prefixes.items():
        found = glue.get_table(DatabaseName=DATABASE, Name=table)["Table"]
        if table == PARTITIONED:
            calls, old = _partition_calls(glue, found, prefix, lake, periods[table])
        else:
            calls, old = _plain_calls(found, f"s3://{lake}/{prefix}")
        for location in old:
            _old_key(lake, table, location)
        plans.append((table, calls, old))
    previous: dict[str, list[str]] = {}
    tagged = 0
    for table, calls, old in plans:
        _apply(glue, calls)
        tagged += _tag(s3, lake, table, old, prefixes[table])
        previous[table] = old
    return {"batch_id": batch_id, "previous": previous, "tagged": tagged}
