from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import LAKE, LANDING, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.copy_to_bronze import handler
from ledgerpipe.schema import TABLES

BATCH = "seed-1-small"


def event(batch_id=BATCH):
    return {"batch_id": batch_id, "landing_bucket": LANDING, "report_bucket": LAKE}


def files(tag=""):
    return {f"{table}.csv": f"{table},{tag}\n".encode() for table in TABLES}


def expected_keys(batch_id=BATCH):
    return sorted(f"bronze/{t}/batch_id={batch_id}/{t}.csv" for t in TABLES)


def body(aws, key):
    return aws.s3.get_object(Bucket=LAKE, Key=key)["Body"].read()


def test_every_table_is_copied_to_its_bronze_key(aws):
    aws.upload(BATCH, files())
    result = handler(event(), None)
    assert sorted(result["keys"]) == expected_keys()
    assert result["batch_id"] == BATCH
    assert aws.keys(LAKE, "bronze/") == expected_keys()
    for table in TABLES:
        key = f"bronze/{table}/batch_id={BATCH}/{table}.csv"
        assert body(aws, key) == f"{table},\n".encode()
    assert len(aws.keys(LANDING, f"batches/{BATCH}/")) == len(TABLES) + 1


def test_outside_aws_settings_do_not_reach_moto(outside_aws_settings, aws):
    aws.upload(BATCH, files())
    assert sorted(handler(event(), None)["keys"]) == expected_keys()
    assert aws.keys(LAKE, "bronze/") == expected_keys()


def test_manifest_is_not_copied(aws):
    aws.upload(BATCH, files())
    handler(event(), None)
    assert not [k for k in aws.keys(LAKE, "bronze/") if "manifest" in k]


def test_other_batches_are_left_alone(aws):
    aws.upload(BATCH, files("one"))
    aws.upload("other", files("two"))
    handler(event("other"), None)
    assert aws.keys(LAKE, "bronze/") == expected_keys("other")


def test_retry_gives_the_same_state(aws):
    aws.upload(BATCH, files("one"))
    first = handler(event(), None)
    before = {k: body(aws, k) for k in aws.keys(LAKE, "bronze/")}
    second = handler(event(), None)
    after = {k: body(aws, k) for k in aws.keys(LAKE, "bronze/")}
    assert first == second
    assert before == after


def test_a_file_replaced_after_the_upload_is_copied_in_its_new_form(aws):
    aws.upload(BATCH, files("checked"))
    key = f"batches/{BATCH}/vendors.csv"
    aws.s3.put_object(Bucket=LANDING, Key=key, Body=b"replaced")
    handler(event(), None)
    assert body(aws, f"bronze/vendors/batch_id={BATCH}/vendors.csv") == b"replaced"


def test_missing_file_copies_nothing(aws):
    partial = {k: v for k, v in files().items() if k != "vendors.csv"}
    aws.upload(BATCH, partial)
    with pytest.raises(
        HandlerError,
        match=exact(f"landing file batches/{BATCH}/vendors.csv is missing"),
    ):
        handler(event(), None)
    assert aws.keys(LAKE, "bronze/") == []


def test_head_error_other_than_missing_is_an_aws_failure(aws):
    aws.upload(BATCH, files())
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
    with mock.patch.object(aws.s3, "head_object", side_effect=denied):
        with pytest.raises(
            HandlerError, match=exact("AWS call HeadObject failed: AccessDenied")
        ):
            handler(event(), None)
    assert aws.keys(LAKE, "bronze/") == []


def test_failed_copy_then_retry_finishes_the_batch(aws):
    aws.upload(BATCH, files("one"))
    real = aws.s3.copy_object
    calls = []

    def flaky(**kwargs):
        calls.append(kwargs["Key"])
        if len(calls) == 3:
            raise ClientError({"Error": {"Code": "SlowDown"}}, "CopyObject")
        return real(**kwargs)

    with mock.patch.object(aws.s3, "copy_object", side_effect=flaky):
        with pytest.raises(
            HandlerError, match=exact("AWS call CopyObject failed: SlowDown")
        ):
            handler(event(), None)
    assert len(aws.keys(LAKE, "bronze/")) == 2
    handler(event(), None)
    assert aws.keys(LAKE, "bronze/") == expected_keys()


def test_bad_batch_id_is_refused(aws):
    with pytest.raises(HandlerError, match=exact(f"batch_id 'A/B' must match {RULE}")):
        handler(event("A/B"), None)


def test_bucket_must_match_the_environment(aws, monkeypatch):
    monkeypatch.setenv("LANDING_BUCKET", LANDING)
    bad = {**event(), "landing_bucket": "other-bucket"}
    with pytest.raises(
        HandlerError,
        match=exact("landing_bucket 'other-bucket' is not the configured bucket"),
    ):
        handler(bad, None)


def test_lake_bucket_must_match_the_environment(aws):
    bad = {**event(), "report_bucket": "other-bucket"}
    with pytest.raises(
        HandlerError,
        match=exact("report_bucket 'other-bucket' is not the configured bucket"),
    ):
        handler(bad, None)


def test_environment_variable_is_required(aws, monkeypatch):
    monkeypatch.delenv("LAKE_BUCKET")
    with pytest.raises(
        HandlerError, match=exact("environment variable LAKE_BUCKET is not set")
    ):
        handler(event(), None)


def test_same_bucket_twice_is_refused(aws, monkeypatch):
    monkeypatch.setenv("LANDING_BUCKET", LAKE)
    bad = {**event(), "landing_bucket": LAKE}
    with pytest.raises(
        HandlerError,
        match=exact("landing_bucket and report_bucket must be different buckets"),
    ):
        handler(bad, None)


def test_missing_field_is_refused(aws):
    bad = {"batch_id": BATCH, "landing_bucket": LANDING}
    with pytest.raises(
        HandlerError, match=exact("report_bucket is missing or not text")
    ):
        handler(bad, None)


def test_event_must_be_an_object(aws):
    with pytest.raises(HandlerError, match=exact("event must be an object")):
        handler([], None)


@settings(max_examples=200)
@given(random=JSON)
def test_random_events_raise_only_handler_error(random):
    with pytest.raises(HandlerError):
        handler(random, None)


@settings(max_examples=15, deadline=None, suppress_health_check=list(HealthCheck))
@given(batch_id=st.from_regex(r"[a-z0-9-]{1,40}", fullmatch=True))
def test_any_batch_id_maps_to_its_own_bronze_keys(aws, batch_id):
    aws.upload(batch_id, files(batch_id))
    handler(event(batch_id), None)
    keys = [k for k in aws.keys(LAKE, "bronze/") if f"batch_id={batch_id}/" in k]
    assert keys == expected_keys(batch_id)
    for table in TABLES:
        key = f"bronze/{table}/batch_id={batch_id}/{table}.csv"
        assert body(aws, key) == f"{table},{batch_id}\n".encode()
