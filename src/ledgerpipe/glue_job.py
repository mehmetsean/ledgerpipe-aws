from __future__ import annotations

import argparse
import io
import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from ledgerpipe.handlers.clients import get_client
from ledgerpipe.handlers.common import aws_failure
from ledgerpipe.landing import LandingError, read_table
from ledgerpipe.manifest import BATCH_ID
from ledgerpipe.schema import TABLES
from ledgerpipe.transform import TransformError, write_parquet

PARTITIONED = {"journal_lines": "period"}
MAX_ERROR = 200


def _args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="ledgerpipe-transform", allow_abbrev=False)
    parser.add_argument("--batch_id", required=True)
    parser.add_argument("--landing_bucket", required=True)
    parser.add_argument("--report_bucket", required=True)
    parser.add_argument("--LAKE_BUCKET", default="")
    found, _ = parser.parse_known_args(list(argv))
    return found


def _convert(s3: Any, bucket: str, batch_id: str, table: str, out: Path) -> list[Path]:
    key = f"bronze/{table}/batch_id={batch_id}/{table}.csv"
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    stream = io.TextIOWrapper(body, encoding="utf-8", newline="")
    try:
        rows = read_table(stream, table)
        return write_parquet(table, rows, out, PARTITIONED.get(table))
    finally:
        stream.close()


def _run(args: argparse.Namespace) -> None:
    batch_id = args.batch_id
    if not BATCH_ID.fullmatch(batch_id):
        raise TransformError(f"batch_id {batch_id[:80]!r} must match [a-z0-9-]{{1,40}}")
    bucket = args.report_bucket
    wanted = os.environ.get("LAKE_BUCKET", "") or args.LAKE_BUCKET
    if not wanted:
        raise TransformError("environment variable LAKE_BUCKET is not set")
    if bucket != wanted:
        raise TransformError(f"report_bucket {bucket[:80]!r} is not the lake bucket")
    s3 = get_client("s3")
    with tempfile.TemporaryDirectory() as work:
        made = []
        for table in TABLES:
            out = Path(work) / table
            for path in _convert(s3, bucket, batch_id, table, out):
                made.append((table, out, path))
        for table, out, path in made:
            name = path.relative_to(out).as_posix()
            key = f"silver/{table}/batch_id={batch_id}/{name}"
            s3.upload_file(str(path), bucket, key)


def main(argv: Sequence[str]) -> int:
    try:
        args = _args(argv)
    except SystemExit:
        return 2
    try:
        _run(args)
    except (LandingError, TransformError) as error:
        where = str(error).split(": ", 1)[0][:MAX_ERROR]
        print(f"transform failed: {where}", file=sys.stderr)
        return 1
    except ClientError as error:
        print(f"transform failed: {aws_failure(error)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
