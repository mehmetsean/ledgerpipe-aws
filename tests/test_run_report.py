import json
from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import HealthCheck, given, settings
from hypothesis import event as note

from conftest import LAKE, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.run_report import (
    MAX_CHECKS,
    MAX_SAMPLES,
    MAX_TEXT,
    handler,
)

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
        "checks": None,
        "cost": None,
        "label": "Synthetic data. Decision support only.",
    }


def test_trailing_z_is_utc(aws):
    result = handler(
        event(started_at="2026-11-25T10:00:00Z", finished_at="2026-11-25T10:00:07Z"),
        None,
    )
    assert result["seconds"] == 7.0
    body = aws.s3.get_object(Bucket=LAKE, Key=result["report_key"])["Body"]
    assert json.loads(body.read())["started_at"] == "2026-11-25T10:00:00+00:00"


@pytest.mark.parametrize("counts", ["missing", None])
def test_failed_run_may_have_no_counts(aws, counts):
    changes = {"status": "failed"}
    bad = event(**changes)
    if counts == "missing":
        del bad["counts"]
    else:
        bad["counts"] = None
    result = handler(bad, None)
    body = aws.s3.get_object(Bucket=LAKE, Key=result["report_key"])["Body"]
    saved = json.loads(body.read())
    assert saved["status"] == "failed"
    assert saved["counts"] is None


def test_failed_run_with_counts_keeps_them(aws):
    result = handler(event(status="failed"), None)
    body = aws.s3.get_object(Bucket=LAKE, Key=result["report_key"])["Body"]
    assert json.loads(body.read())["counts"] == {
        "checks": 42,
        "blocking": 0,
        "warnings": 3,
    }


def test_failed_run_with_bad_counts_is_rejected(aws):
    with pytest.raises(HandlerError, match=exact("counts must be an object")):
        handler(event(status="failed", counts="x"), None)


def test_other_statuses_need_counts(aws):
    bad = event(status="rejected")
    del bad["counts"]
    with pytest.raises(HandlerError, match=exact("counts must be an object")):
        handler(bad, None)


def test_report_bucket_must_match_the_environment(aws, monkeypatch):
    monkeypatch.setenv("LAKE_BUCKET", "other-bucket")
    message = f"report_bucket {LAKE!r} is not the configured bucket"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(), None)
    assert aws.keys(LAKE, "runs/") == []


def test_aws_errors_become_short_handler_errors(aws):
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
    with mock.patch.object(aws.s3, "put_object", side_effect=denied):
        with pytest.raises(
            HandlerError, match=exact("AWS call PutObject failed: AccessDenied")
        ):
            handler(event(), None)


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


CHECK = {
    "name": "entry_balanced",
    "table": "journal_lines",
    "severity": "error",
    "failed_rows": 2,
    "sample_ids": ["JE-1", "JE-2"],
}
WARN = {
    "name": "duplicate_payment",
    "table": "ap_payments",
    "severity": "warn",
    "failed_rows": 0,
    "sample_ids": [],
}
TWO = {"checks": 2, "blocking": 1, "warnings": 0}
USAGE = {
    "lambda_gb_seconds": "12.5",
    "lambda_requests": 3000,
    "sfn_transitions": 40,
    "glue_dpu_seconds": "90",
    "glue_capacity_dpu": "1",
    "athena_bytes": [5000000, 52428801],
    "s3_puts": 200,
    "s3_gets": 1000,
}
CHECK_KEYS = "('name', 'table', 'severity', 'failed_rows', 'sample_ids')"


def saved(aws):
    body = aws.s3.get_object(Bucket=LAKE, Key=f"runs/{BATCH}/report.json")["Body"]
    return json.loads(body.read())


def test_check_results_are_written_as_given(aws):
    handler(event(status="rejected", counts=TWO, checks=[CHECK, WARN]), None)
    assert saved(aws)["checks"] == [CHECK, WARN]
    assert saved(aws)["cost"] is None


def test_empty_check_list_is_kept_apart_from_no_list(aws):
    none = {"checks": 0, "blocking": 1, "warnings": 0}
    handler(event(status="rejected", counts=none, checks=[]), None)
    assert saved(aws)["checks"] == []


def test_usage_becomes_the_hand_computed_estimate(aws):
    handler(event(usage=USAGE), None)
    cost = saved(aws)["cost"]
    assert cost["run_total"] == "0.0145281494"
    assert (
        cost["label"] == "Estimate from a dated price file and local usage. Not a bill."
    )
    assert cost["items"][0] == {
        "name": "lambda_gb_seconds",
        "quantity": "12.5",
        "unit": "GB-second",
        "cost": "0.0002083338",
    }
    assert [i["name"] for i in cost["fixed_monthly"]] == ["kms_key"]
    assert saved(aws)["checks"] is None


def test_null_checks_and_usage_mean_absent(aws):
    handler(event(checks=None, usage=None), None)
    assert saved(aws)["checks"] is None
    assert saved(aws)["cost"] is None


def test_failed_run_without_counts_may_carry_checks(aws):
    handler(event(status="failed", counts=None, checks=[CHECK]), None)
    assert saved(aws)["checks"] == [CHECK]


def check(**changes):
    return [{**CHECK, **changes}, WARN]


def without(name):
    return [{k: v for k, v in CHECK.items() if k != name}, WARN]


@pytest.mark.parametrize(
    "checks, message",
    [
        ("text", "checks must be a list"),
        ({"a": 1}, "checks must be a list"),
        ([CHECK], "counts.checks is 2 but checks has 1 items"),
        ([CHECK, "x"], "checks[1] must be an object"),
        (without("table"), f"checks[0] must have exactly the keys {CHECK_KEYS}"),
        (check(extra=1), f"checks[0] must have exactly the keys {CHECK_KEYS}"),
        (check(name=7), "checks[0].name must be text"),
        (check(table=None), "checks[0].table must be text"),
        (
            check(name="n" * (MAX_TEXT + 1)),
            f"checks[0].name must be at most {MAX_TEXT} characters",
        ),
        (check(severity="info"), "checks[0].severity must be 'error' or 'warn'"),
        (check(severity=["error"]), "checks[0].severity must be 'error' or 'warn'"),
        (check(failed_rows=True), "checks[0].failed_rows must be an integer"),
        (check(failed_rows="2"), "checks[0].failed_rows must be an integer"),
        (
            check(failed_rows=-1),
            "checks[0].failed_rows must be from 0 to 1000000000",
        ),
        (
            check(failed_rows=10**9 + 1),
            "checks[0].failed_rows must be from 0 to 1000000000",
        ),
        (check(sample_ids="JE-1"), "checks[0].sample_ids must be a list"),
        (
            check(sample_ids=["x"] * (MAX_SAMPLES + 1)),
            f"checks[0].sample_ids must have at most {MAX_SAMPLES} items",
        ),
        (check(sample_ids=["ok", 5]), "checks[0].sample_ids[1] must be text"),
        (
            check(sample_ids=["s" * (MAX_TEXT + 1)]),
            f"checks[0].sample_ids[0] must be at most {MAX_TEXT} characters",
        ),
    ],
)
def test_bad_checks(aws, checks, message):
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(status="rejected", counts=TWO, checks=checks), None)
    assert aws.keys(LAKE, "runs/") == []


def test_check_limits_are_reached(aws):
    full = {
        **CHECK,
        "name": "n" * MAX_TEXT,
        "failed_rows": 10**9,
        "sample_ids": ["s" * MAX_TEXT] * MAX_SAMPLES,
    }
    many = [full] * MAX_CHECKS
    counts = {"checks": MAX_CHECKS, "blocking": 1, "warnings": 0}
    handler(event(status="rejected", counts=counts, checks=many), None)
    assert len(saved(aws)["checks"]) == MAX_CHECKS
    assert saved(aws)["checks"][-1] == full


def test_one_check_above_the_limit_is_rejected(aws):
    many = [CHECK] * (MAX_CHECKS + 1)
    counts = {"checks": MAX_CHECKS + 1, "blocking": 1, "warnings": 0}
    message = f"checks must have at most {MAX_CHECKS} items"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(status="rejected", counts=counts, checks=many), None)
    assert aws.keys(LAKE, "runs/") == []


def usage_without(name):
    return {k: v for k, v in USAGE.items() if k != name}


@pytest.mark.parametrize(
    "usage, message",
    [
        ("text", "usage must be an object"),
        ({**USAGE, "other": 1}, "usage has the unknown key 'other'"),
        (
            {**USAGE, "lambda_gb_seconds": 12.5},
            "usage.lambda_gb_seconds must be plain digit text",
        ),
        (
            {**USAGE, "lambda_gb_seconds": "1e3"},
            "usage.lambda_gb_seconds must be plain digit text",
        ),
        (
            {**USAGE, "glue_dpu_seconds": "-1"},
            "usage.glue_dpu_seconds must be plain digit text",
        ),
        (
            {**USAGE, "glue_dpu_seconds": "1\n"},
            "usage.glue_dpu_seconds must be plain digit text",
        ),
        (
            usage_without("glue_dpu_seconds"),
            "usage.glue_dpu_seconds must be plain digit text",
        ),
        (
            usage_without("glue_capacity_dpu"),
            "usage.glue_capacity_dpu must be plain digit text",
        ),
        (
            {**USAGE, "glue_capacity_dpu": "0"},
            "usage.glue_capacity_dpu: must be above zero, got Decimal('0')",
        ),
        (
            {**USAGE, "lambda_gb_seconds": "1" * 31},
            "usage.lambda_gb_seconds: too many digits, got "
            "Decimal('1111111111111111111111111111111')",
        ),
        (
            {**USAGE, "lambda_requests": "3"},
            "usage.lambda_requests: expected an integer, got '3'",
        ),
        (
            usage_without("s3_gets"),
            "usage.s3_gets: expected an integer, got None",
        ),
        (
            {**USAGE, "s3_puts": -1},
            "usage.s3_puts: must not be negative, got -1",
        ),
        (
            {**USAGE, "athena_bytes": 5},
            "usage.athena_bytes: expected a list of integers, got 5",
        ),
        (
            {**USAGE, "athena_bytes": [1, True]},
            "usage.athena_bytes: expected an integer, got True",
        ),
    ],
)
def test_bad_usage(aws, usage, message):
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(usage=usage), None)
    assert aws.keys(LAKE, "runs/") == []


def test_missing_price_file_is_a_short_handler_error(aws, monkeypatch, tmp_path):
    from ledgerpipe.handlers import run_report

    monkeypatch.setattr(run_report, "PRICES_PATH", tmp_path / "none.toml")
    where = tmp_path / "none.toml"
    message = (
        f"cost estimate failed: prices file {where}: cannot read (FileNotFoundError)"
    )
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(usage=USAGE), None)
    assert aws.keys(LAKE, "runs/") == []


@settings(max_examples=200, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(checks=JSON, usage=JSON)
def test_random_checks_and_usage_raise_only_handler_error(aws, checks, usage):
    counts = {"checks": 0, "blocking": 0, "warnings": 0}
    try:
        handler(event(counts=counts, checks=checks, usage=usage), None)
    except HandlerError:
        note("refused")
    else:
        note("written")
        assert checks in (None, [])
        assert usage is None
