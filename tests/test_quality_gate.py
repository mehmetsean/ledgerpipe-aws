import csv
import io
import json
from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import given, settings
from synthbiz.cli import main

from conftest import LAKE, LANDING, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.quality_gate import handler
from ledgerpipe.landing import LandingError
from ledgerpipe.schema import TABLES

BATCH = "seed-1-small"


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    out = tmp_path_factory.mktemp("gate") / "batch"
    args = ["generate", "--seed", "1", "--months", "2", "--size", "small"]
    assert main([*args, "--format", "csv", "--out", str(out)]) == 0
    return {f"{t}.csv": (out / f"{t}.csv").read_bytes() for t in TABLES}


def event(batch_id=BATCH):
    return {"batch_id": batch_id, "landing_bucket": LANDING, "report_bucket": LAKE}


def unbalance(data):
    rows = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
    column = rows[0].index("debit_cents")
    for row in rows[1:]:
        if int(row[column]) > 0:
            row[column] = str(int(row[column]) + 1)
            break
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def report(aws, name="quality.json"):
    body = aws.s3.get_object(Bucket=LAKE, Key=f"runs/{BATCH}/{name}")["Body"]
    return json.loads(body.read())


def test_clean_batch_passes(aws, files):
    aws.upload(BATCH, files)
    result = handler(event(), None)
    assert result["passed"] is True
    assert result["error"] == ""
    assert result["rejected_prefix"] == ""
    assert result["counts"]["blocking"] == 0
    assert result["counts"]["checks"] > len(TABLES)
    assert result["report_key"] == f"runs/{BATCH}/quality.json"
    saved = report(aws)
    assert saved["passed"] is True
    assert len(saved["results"]) == result["counts"]["checks"]
    assert aws.keys(LANDING, "rejected/") == []


def test_unbalanced_entry_rejects_the_batch(aws, files):
    bad = {**files, "journal_lines.csv": unbalance(files["journal_lines.csv"])}
    aws.upload(BATCH, bad)
    result = handler(event(), None)
    assert result["passed"] is False
    assert result["counts"]["blocking"] == 1
    assert result["rejected_prefix"] == f"rejected/{BATCH}/"
    copied = aws.keys(LANDING, f"rejected/{BATCH}/")
    original = aws.keys(LANDING, f"batches/{BATCH}/")
    assert len(original) == len(TABLES) + 1
    assert [k.split("/", 2)[2] for k in copied] == [
        k.split("/", 2)[2] for k in original
    ]
    saved = report(aws)
    failing = [
        r for r in saved["results"] if r["failed_rows"] > 0 and r["severity"] == "error"
    ]
    assert [r["name"] for r in failing] == ["entry_balanced"]
    assert failing[0]["failed_rows"] == 1
    body = aws.s3.get_object(Bucket=LANDING, Key=f"rejected/{BATCH}/journal_lines.csv")
    assert body["Body"].read() == bad["journal_lines.csv"]


def test_missing_table_blocks(aws, files):
    partial = {k: v for k, v in files.items() if k != "vendors.csv"}
    aws.upload(BATCH, partial)
    result = handler(event(), None)
    assert result["passed"] is False
    assert result["rejected_prefix"] == f"rejected/{BATCH}/"
    saved = report(aws)
    names = [(r["name"], r["table"]) for r in saved["results"] if r["failed_rows"]]
    assert ("table_present", "vendors") in names
    copied = aws.keys(LANDING, f"rejected/{BATCH}/")
    assert len(copied) == len(partial) + 1
    assert f"rejected/{BATCH}/customers.csv" in copied


def test_unreadable_table_blocks_with_the_reason(aws, files):
    bad = {**files, "vendors.csv": b"wrong,header\n1,2\n"}
    aws.upload(BATCH, bad)
    result = handler(event(), None)
    assert result["passed"] is False
    assert result["error"].startswith("vendors line 1: header mismatch")
    assert result["counts"] == {"checks": 0, "blocking": 1, "warnings": 0}
    assert report(aws)["error"] == result["error"]
    assert aws.keys(LANDING, f"rejected/{BATCH}/")


def duplicates(aws):
    saved = report(aws)
    found = [r for r in saved["results"] if r["name"] == "duplicate_payment"]
    assert len(found) == 1
    return found[0]


def test_warning_does_not_block(aws, files):
    aws.upload(BATCH, files)
    handler(event(), None)
    before = duplicates(aws)["failed_rows"]
    rows = list(csv.reader(io.StringIO(files["ap_payments.csv"].decode("utf-8"))))
    copy = list(rows[1])
    copy[rows[0].index("payment_id")] = "PAY-DUPLICATE"
    rows.append(copy)
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    bad = {**files, "ap_payments.csv": out.getvalue().encode("utf-8")}
    aws.upload(BATCH, bad)
    result = handler(event(), None)
    found = duplicates(aws)
    assert found["severity"] == "warn"
    assert found["failed_rows"] == before + 1
    assert "PAY-DUPLICATE" in found["sample_ids"]
    failing = [r for r in report(aws)["results"] if r["failed_rows"] > 0]
    assert [r["name"] for r in failing] == ["duplicate_payment"]
    assert result["passed"] is True
    assert result["rejected_prefix"] == ""
    assert result["counts"]["blocking"] == 0
    assert result["counts"]["warnings"] == 1
    assert aws.keys(LANDING, "rejected/") == []


def test_stale_rejected_keys_are_removed(aws, files):
    bad = {**files, "journal_lines.csv": unbalance(files["journal_lines.csv"])}
    aws.upload(BATCH, bad)
    aws.s3.put_object(Bucket=LANDING, Key=f"rejected/{BATCH}/old.csv", Body=b"x")
    aws.s3.put_object(Bucket=LANDING, Key="rejected/other-batch/keep.csv", Body=b"x")
    handler(event(), None)
    copied = aws.keys(LANDING, f"rejected/{BATCH}/")
    assert f"rejected/{BATCH}/old.csv" not in copied
    assert f"rejected/{BATCH}/journal_lines.csv" in copied
    assert aws.keys(LANDING, "rejected/other-batch/") == [
        "rejected/other-batch/keep.csv"
    ]


def test_report_bucket_must_be_the_lake_bucket(aws, files):
    aws.upload(BATCH, files)
    bad = {**event(), "report_bucket": "elsewhere"}
    message = "report_bucket 'elsewhere' is not the configured bucket"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(bad, None)
    assert aws.keys(LAKE, "runs/") == []


def test_listing_follows_every_page(aws, files):
    aws.upload(BATCH, files)
    for number in range(1001):
        key = f"batches/{BATCH}/a{number:04d}.txt"
        aws.s3.put_object(Bucket=LANDING, Key=key, Body=b"x")
    result = handler(event(), None)
    assert result["passed"] is True
    assert result["counts"]["checks"] > len(TABLES)


def test_stale_cleanup_follows_every_page(aws, files):
    bad = {**files, "journal_lines.csv": unbalance(files["journal_lines.csv"])}
    aws.upload(BATCH, bad)
    for number in range(1001):
        key = f"rejected/{BATCH}/old{number:04d}.csv"
        aws.s3.put_object(Bucket=LANDING, Key=key, Body=b"x")
    handler(event(), None)
    copied = aws.keys(LANDING, f"rejected/{BATCH}/")
    assert len(copied) == len(TABLES) + 1
    assert not any("/old" in key for key in copied)


def test_stream_is_closed_when_reading_fails(aws, files):
    aws.upload(BATCH, files)
    streams = []
    closed = []
    real = aws.s3.get_object

    def spy(**kwargs):
        response = real(**kwargs)
        body = response["Body"]
        original = body.close

        def close():
            closed.append(len(streams))
            original()

        body.close = close
        return response

    def broken(stream, table):
        streams.append(stream)
        raise LandingError("broken")
        yield {}

    with mock.patch.object(aws.s3, "get_object", side_effect=spy):
        with mock.patch("ledgerpipe.handlers.quality_gate.read_table", broken):
            result = handler(event(), None)
    assert result["error"] == "broken"
    assert len(streams) == 1
    assert closed == [1]


def test_long_read_error_is_cut_in_the_report(aws, files):
    aws.upload(BATCH, files)
    long = LandingError("x" * 500)
    with mock.patch("ledgerpipe.handlers.quality_gate.run_checks", side_effect=long):
        result = handler(event(), None)
    assert result["error"] == "x" * 200
    assert report(aws)["error"] == "x" * 200


def test_aws_errors_become_short_handler_errors(aws, files):
    aws.upload(BATCH, files)
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
    with mock.patch.object(aws.s3, "put_object", side_effect=denied):
        with pytest.raises(
            HandlerError, match=exact("AWS call PutObject failed: AccessDenied")
        ):
            handler(event(), None)


def test_buckets_must_match_the_environment(aws, files, monkeypatch):
    aws.upload(BATCH, files)
    monkeypatch.setenv("LANDING_BUCKET", LANDING)
    monkeypatch.setenv("LAKE_BUCKET", "other-bucket")
    message = f"report_bucket {LAKE!r} is not the configured bucket"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(), None)
    monkeypatch.setenv("LAKE_BUCKET", LAKE)
    monkeypatch.setenv("LANDING_BUCKET", "other-bucket")
    message = f"landing_bucket {LANDING!r} is not the configured bucket"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(), None)
    assert aws.keys(LAKE, "runs/") == []


def test_empty_batch_is_rejected_and_nothing_is_copied(aws):
    result = handler(event(), None)
    assert result["passed"] is False
    assert result["counts"]["blocking"] == len(TABLES)
    assert aws.keys(LANDING, "rejected/") == []
    assert len(report(aws)["results"]) == len(TABLES)


def test_rows_are_streamed(aws, files):
    aws.upload(BATCH, files)
    reads = []
    real = aws.s3.get_object

    def spy(**kwargs):
        response = real(**kwargs)
        body = response["Body"]
        original = body.read

        def read(amt=None):
            reads.append(amt)
            return original(amt)

        body.read = read
        return response

    with mock.patch.object(aws.s3, "get_object", side_effect=spy):
        assert handler(event(), None)["passed"] is True
    assert reads
    assert all(amount is not None for amount in reads)


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"batch_id": "Bad"}, f"batch_id 'Bad' must match {RULE}"),
        ({"batch_id": None}, "batch_id is missing or not text"),
        ({"landing_bucket": ""}, "landing_bucket is missing or not text"),
        ({"report_bucket": 5}, "report_bucket is missing or not text"),
    ],
)
def test_bad_event_fields(aws, bad, message):
    with pytest.raises(HandlerError, match=exact(message)):
        handler({**event(), **bad}, None)


def test_event_must_be_an_object(aws):
    with pytest.raises(HandlerError, match=exact("event must be an object")):
        handler([], None)


@settings(max_examples=200)
@given(random=JSON)
def test_random_events_raise_only_handler_error(random):
    with pytest.raises(HandlerError):
        handler(random, None)
