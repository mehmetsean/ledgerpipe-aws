import hashlib
import importlib.util
import json
import os
import re

import pytest

# The Airflow test environment only installs the DAG dependencies.
if importlib.util.find_spec("hypothesis") is not None:
    from hypothesis import settings

    settings.register_profile("ledgerpipe", deadline=None)
    settings.load_profile("ledgerpipe")

LANDING = "ledgerpipe-test-landing"
LAKE = "ledgerpipe-test-lake"
RULE = "[a-z0-9-]{1,40}"
DEFINITION = json.dumps({"StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}})


FAKE_AWS_ENV = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_DEFAULT_REGION": "us-east-1",
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true",
}


def fake_aws_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("AWS_"):
            monkeypatch.delenv(name)
    for name, value in FAKE_AWS_ENV.items():
        monkeypatch.setenv(name, value)


def exact(text):
    return "^" + re.escape(text) + "$"


class Aws:
    def __init__(self, s3, sfn, arn):
        self.s3 = s3
        self.sfn = sfn
        self.arn = arn

    def upload(self, batch_id, files, manifest_files=None):
        for name, data in files.items():
            self.s3.put_object(
                Bucket=LANDING,
                Key=f"batches/{batch_id}/{name}",
                Body=data,
                ChecksumAlgorithm="SHA256",
            )
        listed = manifest_files
        if listed is None:
            listed = {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}
        return self.put_manifest(batch_id, listed)

    def put_manifest(self, batch_id, listed):
        body = json.dumps({"files": listed}).encode("utf-8")
        self.s3.put_object(
            Bucket=LANDING,
            Key=f"batches/{batch_id}/manifest.json",
            Body=body,
            ChecksumAlgorithm="SHA256",
        )
        return body

    def keys(self, bucket, prefix):
        found = self.s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
        return sorted(item["Key"] for item in found.get("Contents", []))

    def executions(self):
        return self.sfn.list_executions(stateMachineArn=self.arn)["executions"]


@pytest.fixture
def outside_aws_settings(monkeypatch):
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "http://127.0.0.1:9")
    monkeypatch.setenv("AWS_PROFILE", "ledgerpipe-missing-profile")


@pytest.fixture
def aws(monkeypatch):
    import boto3
    from moto import mock_aws

    from ledgerpipe.handlers import clients

    fake_aws_env(monkeypatch)
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=LANDING)
        s3.create_bucket(Bucket=LAKE)
        sfn = boto3.client("stepfunctions")
        made = sfn.create_state_machine(
            name="ledgerpipe-run",
            definition=DEFINITION,
            roleArn="arn:aws:iam::123456789012:role/test",
        )
        arn = made["stateMachineArn"]
        monkeypatch.setenv("STATE_MACHINE_ARN", arn)
        monkeypatch.setenv("LAKE_BUCKET", LAKE)
        monkeypatch.setenv("LANDING_BUCKET", LANDING)
        monkeypatch.setitem(clients.OVERRIDES, "s3", s3)
        monkeypatch.setitem(clients.OVERRIDES, "stepfunctions", sfn)
        yield Aws(s3, sfn, arn)
