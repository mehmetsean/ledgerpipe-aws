import json

import pytest
from hypothesis import given, settings

from conftest import LAKE, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.run_report import handler

BATCH = "seed-1-small"
STATUSES = "('succeeded', 'rejected', 'failed')"


def event(**changes):
    base = {
        "batch_id": BATCH,
        "status": "succeeded",
        "report_bucket": LAKE,
        "started_at": "2026-11-25T10:00:00+00:00",
        "finished_at": "2026-11-25T10:02:30.500000+00:00",
        "counts": {"checks": 42, "blocking": 0, "warnings": 3},
    }
    return {**base, **changes}


def test_report_is_written(aws):
    result = handler(event(), None)
    assert result == {
        "batch_id": BATCH,
        "report_key": f"runs/{BATCH}/report.json",
        "seconds": 150.5,
    }
    body = aws.s3.get_object(Bucket=LAKE, Key=result["report_key"])["Body"]
    assert json.loads(body.read()) == {
        "batch_id": BATCH,
        "status": "succeeded",
        "started_at": "2026-11-25T10:00:00+00:00",
        "finished_at": "2026-11-25T10:02:30.500000+00:00",
        "seconds": 150.5,
        "counts": {"checks": 42, "blocking": 0, "warnings": 3},
        "label": "Synthetic data. Decision support only.",
    }


def test_offsets_are_compared_in_utc(aws):
    result = handler(
        event(
            started_at="2026-11-25T12:00:00+02:00",
            finished_at="2026-11-25T10:01:00+00:00",
        ),
        None,
    )
    assert result["seconds"] == 60.0


def test_zero_length_run_is_allowed(aws):
    same = "2026-11-25T10:00:00+00:00"
    assert handler(event(started_at=same, finished_at=same), None)["seconds"] == 0.0


@pytest.mark.parametrize("status", ["succeeded", "rejected", "failed"])
def test_each_status(aws, status):
    handler(event(status=status), None)
    body = aws.s3.get_object(Bucket=LAKE, Key=f"runs/{BATCH}/report.json")["Body"]
    assert json.loads(body.read())["status"] == status


GOOD = {"checks": 1, "blocking": 0, "warnings": 0}


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"batch_id": "BAD"}, f"batch_id 'BAD' must match {RULE}"),
        (
            {"status": "done"},
            f"status 'done' must be one of {STATUSES}",
        ),
        (
            {"status": None},
            f"status None must be one of {STATUSES}",
        ),
        ({"report_bucket": " "}, "report_bucket is missing or not text"),
        ({"started_at": "yesterday"}, "started_at 'yesterday' is not an ISO time"),
        ({"started_at": None}, "started_at is missing or not text"),
        (
            {"finished_at": "2026-11-25T10:00:00"},
            "finished_at '2026-11-25T10:00:00' has no time zone",
        ),
        (
            {"finished_at": "2026-11-25T09:59:59+00:00"},
            "finished_at is before started_at",
        ),
        ({"counts": None}, "counts must be an object"),
        ({"counts": {**GOOD, "checks": True}}, "counts.checks must be an integer"),
        ({"counts": {**GOOD, "blocking": "0"}}, "counts.blocking must be an integer"),
        (
            {"counts": {**GOOD, "warnings": -1}},
            "counts.warnings must be from 0 to 1000000000",
        ),
        (
            {"counts": {**GOOD, "checks": 10**9 + 1}},
            "counts.checks must be from 0 to 1000000000",
        ),
        (
            {"counts": {"checks": 1, "blocking": 0}},
            "counts.warnings must be an integer",
        ),
    ],
)
def test_bad_events(aws, changes, message):
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(**changes), None)
    assert aws.keys(LAKE, "runs/") == []


def test_largest_count_is_allowed(aws):
    big = {"checks": 10**9, "blocking": 0, "warnings": 0}
    handler(event(counts=big), None)
    assert aws.keys(LAKE, "runs/") == [f"runs/{BATCH}/report.json"]


def test_event_must_be_an_object(aws):
    with pytest.raises(HandlerError, match=exact("event must be an object")):
        handler("text", None)


@settings(max_examples=200)
@given(random=JSON)
def test_random_events_raise_only_handler_error(random):
    with pytest.raises(HandlerError):
        handler(random, None)
