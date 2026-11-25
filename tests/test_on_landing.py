import hashlib
import json
from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import LAKE, LANDING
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


def test_bad_batch_id_is_rejected(aws):
    with pytest.raises(HandlerError, match=r"batch_id 'Bad_Id' must match"):
        handler(event("Bad_Id"), None)
    assert aws.executions() == []


def test_too_long_batch_id_is_rejected(aws):
    handler_error = r"must match \[a-z0-9-\]\{1,40\}"
    with pytest.raises(HandlerError, match=handler_error):
        handler(event("a" * 41), None)
    aws.upload("a" * 40, FILES)
    assert handler(event("a" * 40), None)["status"] == "started"


def test_other_key_is_rejected(aws):
    with pytest.raises(HandlerError, match="is not batches/<batch_id>/manifest.json"):
        handler(event(name="vendors.csv"), None)


def test_wrong_detail_type(aws):
    bad = {**event(), "detail-type": "Object Deleted"}
    with pytest.raises(HandlerError, match="detail-type must be 'Object Created'"):
        handler(bad, None)


def test_missing_manifest_object(aws):
    with pytest.raises(HandlerError, match="manifest 'batches/seed-1-small/manif"):
        handler(event(), None)


def test_bad_manifest_json(aws):
    aws.s3.put_object(Bucket=LANDING, Key=f"batches/{BATCH}/manifest.json", Body=b"{")
    with pytest.raises(HandlerError, match="manifest is not valid JSON"):
        handler(event(), None)


def test_manifest_not_utf8(aws):
    aws.s3.put_object(
        Bucket=LANDING, Key=f"batches/{BATCH}/manifest.json", Body=b"\xff"
    )
    with pytest.raises(HandlerError, match="manifest is not valid UTF-8"):
        handler(event(), None)


def test_manifest_too_large(aws):
    body = b" " * 1_000_001
    aws.s3.put_object(Bucket=LANDING, Key=f"batches/{BATCH}/manifest.json", Body=body)
    with pytest.raises(HandlerError, match="manifest is larger than 1000000 bytes"):
        handler(event(), None)


def test_missing_environment(aws, monkeypatch):
    monkeypatch.delenv("STATE_MACHINE_ARN")
    with pytest.raises(
        HandlerError, match="environment variable STATE_MACHINE_ARN is not set"
    ):
        handler(event(), None)


def test_other_s3_errors_are_not_hidden(aws):
    aws.upload(BATCH, FILES)
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
    with mock.patch.object(aws.s3, "head_object", side_effect=denied):
        with pytest.raises(ClientError, match="AccessDenied"):
            handler(event(), None)
    with mock.patch.object(aws.s3, "get_object", side_effect=denied):
        with pytest.raises(ClientError, match="AccessDenied"):
            handler(event(), None)
    assert aws.executions() == []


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
