import hashlib
import json
import re

import pytest
from hypothesis import settings

settings.register_profile("ledgerpipe", deadline=None)
settings.load_profile("ledgerpipe")

LANDING = "ledgerpipe-test-landing"
LAKE = "ledgerpipe-test-lake"
RULE = "[a-z0-9-]{1,40}"
DEFINITION = json.dumps({"StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}})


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
def aws(monkeypatch):
    import boto3
    from moto import mock_aws

    from ledgerpipe.handlers import clients

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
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
