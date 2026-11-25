import hashlib
import json
from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import LAKE, LANDING, RULE, exact
from event_strategies import JSON
from ledgerpipe.handlers import clients
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.on_landing import execution_name, handler
from ledgerpipe.manifest import BATCH_ID

FILES = {"vendors.csv": b"a,b\n1,2\n", "customers.csv": b"c\n3\n"}
BATCH = "seed-1-small"


def event(batch_id=BATCH, name="manifest.json", bucket=LANDING):
    return {
        "version": "0",
        "detail-type": "Object Created",
        "source": "aws.s3",
        "detail": {
            "bucket": {"name": bucket},
            "object": {"key": f"batches/{batch_id}/{name}"},
        },
    }


def test_complete_batch_starts_one_execution(aws):
    raw = aws.upload(BATCH, FILES)
    result = handler(event(), None)
    name = f"batch-{BATCH}-{hashlib.sha256(raw).hexdigest()[:12]}"
    assert result["status"] == "started"
    assert result["execution_name"] == name
    assert result["problems"] == []
    runs = aws.executions()
    assert [r["name"] for r in runs] == [name]
    assert result["execution_arn"] == runs[0]["executionArn"]
    described = aws.sfn.describe_execution(executionArn=runs[0]["executionArn"])
    assert json.loads(described["input"]) == {
        "batch_id": BATCH,
        "landing_bucket": LANDING,
        "report_bucket": LAKE,
    }


def test_missing_file_starts_nothing_and_names_it(aws):
    listed = {n: hashlib.sha256(d).hexdigest() for n, d in FILES.items()}
    aws.upload(BATCH, {"vendors.csv": FILES["vendors.csv"]}, listed)
    result = handler(event(), None)
    assert result["status"] == "incomplete"
    assert result["problems"] == ["customers.csv"]
    assert result["execution_name"] == ""
    assert aws.executions() == []


def test_bad_hash_starts_nothing_and_names_it(aws):
    listed = {n: hashlib.sha256(d).hexdigest() for n, d in FILES.items()}
    listed["vendors.csv"] = hashlib.sha256(b"other").hexdigest()
    aws.upload(BATCH, FILES, listed)
    result = handler(event(), None)
    assert result["status"] == "incomplete"
    assert result["problems"] == ["vendors.csv"]
    assert aws.executions() == []


def test_file_without_checksum_is_named(aws):
    aws.upload(BATCH, {"customers.csv": FILES["customers.csv"]})
    aws.s3.put_object(Bucket=LANDING, Key=f"batches/{BATCH}/plain.csv", Body=b"x\n")
    listed = {
        "customers.csv": hashlib.sha256(FILES["customers.csv"]).hexdigest(),
        "plain.csv": hashlib.sha256(b"x\n").hexdigest(),
    }
    aws.put_manifest(BATCH, listed)
    result = handler(event(), None)
    assert result["problems"] == ["plain.csv"]
    assert aws.executions() == []


def test_repeated_event_starts_nothing_new(aws):
    aws.upload(BATCH, FILES)
    first = handler(event(), None)
    second = handler(event(), None)
    assert first["status"] == "started"
    assert second["status"] == "duplicate"
    assert second["execution_name"] == first["execution_name"]
    assert len(aws.executions()) == 1


def test_race_with_other_input_is_a_duplicate(aws):
    aws.upload(BATCH, FILES)
    raw = aws.s3.get_object(Bucket=LANDING, Key=f"batches/{BATCH}/manifest.json")
    name = execution_name(BATCH, raw["Body"].read())
    aws.sfn.start_execution(stateMachineArn=aws.arn, name=name, input="{}")
    gone = aws.sfn.exceptions.ExecutionDoesNotExist(
        {"Error": {"Code": "ExecutionDoesNotExist"}}, "DescribeExecution"
    )
    with mock.patch.object(aws.sfn, "describe_execution", side_effect=gone):
        result = handler(event(), None)
    assert result["status"] == "duplicate"
    assert len(aws.executions()) == 1


def test_changed_manifest_gets_a_new_name(aws):
    aws.upload(BATCH, FILES)
    first = handler(event(), None)
    aws.upload(BATCH, {**FILES, "extra.csv": b"z\n"})
    second = handler(event(), None)
    assert second["status"] == "started"
    assert second["execution_name"] != first["execution_name"]
    assert len(aws.executions()) == 2


def fails(bad, message):
    with pytest.raises(HandlerError, match=exact(message)):
        handler(bad, None)


def put_manifest_bytes(aws, body):
    key = f"batches/{BATCH}/manifest.json"
    aws.s3.put_object(Bucket=LANDING, Key=key, Body=body)


def test_bad_batch_id_is_rejected(aws):
    fails(event("Bad_Id"), f"batch_id 'Bad_Id' must match {RULE}")
    assert aws.executions() == []


def test_too_long_batch_id_is_rejected(aws):
    fails(event("a" * 41), f"batch_id {'a' * 41!r} must match {RULE}")
    aws.upload("a" * 40, FILES)
    assert handler(event("a" * 40), None)["status"] == "started"


def test_other_key_is_rejected(aws):
    fails(
        event(name="vendors.csv"),
        "key 'batches/seed-1-small/vendors.csv' is not "
        "batches/<batch_id>/manifest.json",
    )


@pytest.mark.parametrize(
    "key", ["batches/a/manifest.json.bak", "batches/a/manifest.json/x"]
)
def test_key_must_match_in_full(aws, key):
    bad = event()
    bad["detail"]["object"]["key"] = key
    fails(bad, f"key {key!r} is not batches/<batch_id>/manifest.json")


def test_wrong_detail_type(aws):
    bad = {**event(), "detail-type": "Object Deleted"}
    fails(bad, "detail-type must be 'Object Created'")


def test_missing_manifest_object(aws):
    fails(event(), "manifest 'batches/seed-1-small/manifest.json' not found")


def test_bad_manifest_json(aws):
    put_manifest_bytes(aws, b"{")
    fails(
        event(),
        "manifest is not valid JSON: "
        "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)",
    )


def test_manifest_not_utf8(aws):
    put_manifest_bytes(aws, b"\xff")
    fails(event(), "manifest is not valid UTF-8")


def test_manifest_too_large(aws):
    put_manifest_bytes(aws, b" " * 1_000_001)
    fails(event(), "manifest is larger than 1000000 bytes")


def test_manifest_at_the_size_limit_is_read(aws):
    put_manifest_bytes(aws, b" " * 1_000_000)
    fails(
        event(),
        "manifest is not valid JSON: "
        "Expecting value: line 1 column 1000001 (char 1000000)",
    )


def test_missing_environment(aws, monkeypatch):
    monkeypatch.delenv("STATE_MACHINE_ARN")
    fails(event(), "environment variable STATE_MACHINE_ARN is not set")


def test_missing_lake_bucket(aws, monkeypatch):
    monkeypatch.delenv("LAKE_BUCKET")
    fails(event(), "environment variable LAKE_BUCKET is not set")


@pytest.mark.parametrize(
    "method, operation", [("head_object", "HeadObject"), ("get_object", "GetObject")]
)
def test_other_s3_errors_become_short_handler_errors(aws, method, operation):
    aws.upload(BATCH, FILES)
    message = "denied for arn:aws:iam::123456789012:role/x"
    denied = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": message}}, operation
    )
    with mock.patch.object(aws.s3, method, side_effect=denied):
        fails(event(), f"AWS call {operation} failed: AccessDenied")
    assert aws.executions() == []


def test_step_functions_errors_become_handler_errors(aws):
    aws.upload(BATCH, FILES)
    denied = ClientError({"Error": {"Code": "AccessDeniedException"}}, "StartExecution")
    with mock.patch.object(aws.sfn, "start_execution", side_effect=denied):
        fails(event(), "AWS call StartExecution failed: AccessDeniedException")


def test_landing_bucket_must_match_the_environment(aws, monkeypatch):
    aws.upload(BATCH, FILES)
    monkeypatch.setenv("LANDING_BUCKET", "other-bucket")
    fails(
        event(),
        f"landing bucket {LANDING!r} is not the configured bucket",
    )
    assert aws.executions() == []
    monkeypatch.setenv("LANDING_BUCKET", LANDING)
    assert handler(event(), None)["status"] == "started"


def test_closed_execution_with_the_same_name_is_a_duplicate(aws):
    aws.upload(BATCH, FILES)
    first = handler(event(), None)
    aws.sfn.stop_execution(executionArn=first["execution_arn"])
    status = aws.sfn.describe_execution(executionArn=first["execution_arn"])["status"]
    assert status == "ABORTED"
    second = handler(event(), None)
    assert second["status"] == "duplicate"
    assert second["execution_name"] == first["execution_name"]
    assert len(aws.executions()) == 1


def test_default_client_factory(aws, monkeypatch):
    monkeypatch.delitem(clients.OVERRIDES, "s3")
    assert clients.get_client("s3").meta.service_model.service_name == "s3"


@given(batch_id=st.from_regex(BATCH_ID, fullmatch=True), raw=st.binary(max_size=200))
def test_execution_name_format(batch_id, raw):
    name = execution_name(batch_id, raw)
    assert len(name) <= 80
    prefix = f"batch-{batch_id}-"
    assert name.startswith(prefix)
    assert name[len(prefix) :] == hashlib.sha256(raw).hexdigest()[:12]


def test_longest_execution_name_is_59_characters():
    assert len(execution_name("a" * 40, b"")) == 59


class Untouched:
    def __getattr__(self, name):
        raise AssertionError("client used")


def call_untouched(random):
    clients.OVERRIDES.update({"s3": Untouched(), "stepfunctions": Untouched()})
    env = {"STATE_MACHINE_ARN": "arn", "LAKE_BUCKET": "b"}
    try:
        with mock.patch.dict("os.environ", env):
            with pytest.raises(HandlerError):
                handler(random, None)
    finally:
        clients.OVERRIDES.clear()


@settings(max_examples=200)
@given(random=JSON)
def test_random_events_raise_only_handler_error(random):
    call_untouched(random)


@settings(max_examples=100)
@given(
    key=st.text(max_size=60),
    bucket=st.one_of(st.text(max_size=10), st.integers(), st.none()),
)
def test_random_keys_raise_only_handler_error(key, bucket):
    detail = {"bucket": {"name": bucket}, "object": {"key": key}}
    call_untouched({"detail-type": "Object Created", "detail": detail})
