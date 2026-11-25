import pytest
from botocore.exceptions import ClientError

from conftest import LAKE
from ledgerpipe.handlers.common import aws_failure, is_missing, put_json, shown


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
