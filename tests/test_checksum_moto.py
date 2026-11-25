import hashlib
import os
import re

import boto3
import pytest
from moto import mock_aws

from conftest import fake_aws_env
from ledgerpipe.checksum import ChecksumError, sha256_hex

BUCKET = "ledgerpipe-test-landing"
PART = 5 * 1024 * 1024


@pytest.fixture
def s3(monkeypatch):
    fake_aws_env(monkeypatch)
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def head(s3, key):
    return s3.head_object(Bucket=BUCKET, Key=key, ChecksumMode="ENABLED")


def test_single_part_upload(s3):
    data = b"abc"
    s3.put_object(Bucket=BUCKET, Key="one", Body=data, ChecksumAlgorithm="SHA256")
    assert sha256_hex(head(s3, "one")) == hashlib.sha256(data).hexdigest()
    assert sha256_hex(head(s3, "one")) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_single_part_head_has_no_composite_signs(s3):
    s3.put_object(Bucket=BUCKET, Key="one", Body=b"abc", ChecksumAlgorithm="SHA256")
    response = head(s3, "one")
    assert "-" not in response["ETag"]
    assert response.get("ChecksumType") in (None, "FULL_OBJECT")
    assert sha256_hex(response)


def test_multipart_upload_is_rejected(s3):
    made = s3.create_multipart_upload(
        Bucket=BUCKET, Key="many", ChecksumAlgorithm="SHA256"
    )
    parts = []
    for number, body in enumerate([b"a" * PART, b"b"], start=1):
        sent = s3.upload_part(
            Bucket=BUCKET,
            Key="many",
            UploadId=made["UploadId"],
            PartNumber=number,
            Body=body,
            ChecksumAlgorithm="SHA256",
        )
        parts.append(
            {
                "PartNumber": number,
                "ETag": sent["ETag"],
                "ChecksumSHA256": sent["ChecksumSHA256"],
            }
        )
    s3.complete_multipart_upload(
        Bucket=BUCKET,
        Key="many",
        UploadId=made["UploadId"],
        MultipartUpload={"Parts": parts},
    )
    with pytest.raises(
        ChecksumError, match=re.escape("composite checksum from a multipart upload")
    ):
        sha256_hex(head(s3, "many"))


def test_object_without_checksum(s3):
    s3.put_object(Bucket=BUCKET, Key="plain", Body=b"abc")
    with pytest.raises(ChecksumError, match=re.escape("ChecksumSHA256 is missing")):
        sha256_hex(head(s3, "plain"))


def test_outside_aws_settings_do_not_reach_moto(outside_aws_settings, s3):
    s3.put_object(Bucket=BUCKET, Key="one", Body=b"abc")
    assert s3.get_object(Bucket=BUCKET, Key="one")["Body"].read() == b"abc"
    assert "AWS_PROFILE" not in os.environ
