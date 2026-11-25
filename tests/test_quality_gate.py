import csv
import io
import json
from unittest import mock

import pytest
from hypothesis import given, settings
from synthbiz.cli import main

from conftest import LAKE, LANDING, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.quality_gate import handler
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
    saved = report(aws)
    names = [(r["name"], r["table"]) for r in saved["results"] if r["failed_rows"]]
    assert ("table_present", "vendors") in names


def test_unreadable_table_blocks_with_the_reason(aws, files):
    bad = {**files, "vendors.csv": b"wrong,header\n1,2\n"}
    aws.upload(BATCH, bad)
    result = handler(event(), None)
    assert result["passed"] is False
    assert result["error"].startswith("vendors line 1: header mismatch")
    assert result["counts"] == {"checks": 0, "blocking": 0, "warnings": 0}
    assert report(aws)["error"] == result["error"]
    assert aws.keys(LANDING, f"rejected/{BATCH}/")


def test_warning_does_not_block(aws, files):
    rows = list(csv.reader(io.StringIO(files["ap_payments.csv"].decode("utf-8"))))
    rows.append(rows[1])
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    bad = {**files, "ap_payments.csv": out.getvalue().encode("utf-8")}
    aws.upload(BATCH, bad)
    result = handler(event(), None)
    saved = report(aws)
    failing = {r["name"] for r in saved["results"] if r["failed_rows"] > 0}
    assert "duplicate_payment" in failing
    assert result["counts"]["warnings"] >= 1
    assert result["passed"] == (result["counts"]["blocking"] == 0)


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
