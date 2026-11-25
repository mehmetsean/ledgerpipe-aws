import pytest
from botocore.exceptions import ClientError

from conftest import LAKE, LANDING, exact
from ledgerpipe.handlers.common import (
    HandlerError,
    aws_failure,
    check_bucket,
    check_run_event,
    is_missing,
    put_json,
    shown,
)


def failure(code):
    return ClientError({"Error": {"Code": code}}, "GetObject")


def test_shown_cuts_at_80_characters():
    assert shown("x" * 200) == "'" + "x" * 79
    assert len(shown("x" * 200)) == 80
    assert shown("x" * 78) == "'" + "x" * 78 + "'"


def test_error_code_is_cut_at_40_characters():
    message = str(aws_failure(failure("A" * 50)))
    assert message == "AWS call GetObject failed: " + "A" * 40
    short = str(aws_failure(failure("A" * 40)))
    assert short == "AWS call GetObject failed: " + "A" * 40


@pytest.mark.parametrize("code", ["404", "NoSuchKey", "NotFound"])
def test_missing_codes(code):
    assert is_missing(failure(code)) is True


def test_other_codes_are_not_missing():
    assert is_missing(failure("AccessDenied")) is False


def test_put_json_sorts_keys_and_sets_the_type(aws):
    put_json(aws.s3, LAKE, "x.json", {"b": 1, "a": {"d": 2, "c": 3}})
    found = aws.s3.get_object(Bucket=LAKE, Key="x.json")
    assert found["ContentType"] == "application/json"
    assert found["Body"].read() == (
        b'{\n  "a": {\n    "c": 3,\n    "d": 2\n  },\n  "b": 1\n}'
    )


def test_bucket_variable_must_be_set(monkeypatch):
    monkeypatch.delenv("LAKE_BUCKET", raising=False)
    with pytest.raises(
        HandlerError, match=exact("environment variable LAKE_BUCKET is not set")
    ):
        check_bucket("report_bucket", LAKE, "LAKE_BUCKET")


def test_bucket_variable_may_not_be_empty(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", "")
    with pytest.raises(
        HandlerError, match=exact("environment variable LAKE_BUCKET is not set")
    ):
        check_bucket("report_bucket", LAKE, "LAKE_BUCKET")


def test_bucket_must_equal_the_variable(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", LAKE)
    assert check_bucket("report_bucket", LAKE, "LAKE_BUCKET") == LAKE
    with pytest.raises(
        HandlerError, match=exact("report_bucket 'x' is not the configured bucket")
    ):
        check_bucket("report_bucket", "x", "LAKE_BUCKET")


def test_run_event_needs_two_different_buckets(monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", LAKE)
    monkeypatch.setenv("LANDING_BUCKET", LAKE)
    event = {"batch_id": "b1", "landing_bucket": LAKE, "report_bucket": LAKE}
    with pytest.raises(
        HandlerError,
        match=exact("landing_bucket and report_bucket must be different buckets"),
    ):
        check_run_event(event)
    monkeypatch.setenv("LANDING_BUCKET", LANDING)
    event["landing_bucket"] = LANDING
    assert check_run_event(event)["landing_bucket"] == LANDING


def test_run_event_fails_without_the_landing_variable(monkeypatch):
    monkeypatch.delenv("LANDING_BUCKET", raising=False)
    event = {"batch_id": "b1", "landing_bucket": LANDING, "report_bucket": LAKE}
    with pytest.raises(
        HandlerError, match=exact("environment variable LANDING_BUCKET is not set")
    ):
        check_run_event(event)
