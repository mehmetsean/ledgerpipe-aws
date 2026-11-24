import base64
import hashlib
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerpipe.checksum import ChecksumError, sha256_hex

ABC_B64 = "ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0="
ABC_HEX = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_hand_derived_value():
    assert sha256_hex({"ChecksumSHA256": ABC_B64}) == ABC_HEX


@given(st.binary(max_size=200))
def test_matches_hashlib(data):
    b64 = base64.b64encode(hashlib.sha256(data).digest()).decode()
    head = {"ChecksumSHA256": b64, "ETag": '"abc"', "ChecksumType": "FULL_OBJECT"}
    assert sha256_hex(head) == hashlib.sha256(data).hexdigest()


def test_missing_checksum():
    with pytest.raises(ChecksumError, match=re.escape("ChecksumSHA256 is missing")):
        sha256_hex({"ETag": '"x"'})


def test_empty_checksum():
    with pytest.raises(ChecksumError, match=re.escape("ChecksumSHA256 is missing")):
        sha256_hex({"ChecksumSHA256": ""})


@pytest.mark.parametrize(
    "head",
    [
        {"ChecksumSHA256": ABC_B64, "ChecksumType": "COMPOSITE"},
        {"ChecksumSHA256": ABC_B64 + "-2"},
        {"ChecksumSHA256": ABC_B64, "ETag": '"e5a8c5272b26fc10581a21089559b006-2"'},
    ],
)
def test_composite_is_rejected(head):
    with pytest.raises(
        ChecksumError, match=re.escape("composite checksum from a multipart upload")
    ):
        sha256_hex(head)


def test_not_base64():
    with pytest.raises(
        ChecksumError, match=re.escape("ChecksumSHA256 is not valid base64")
    ):
        sha256_hex({"ChecksumSHA256": "not base64!"})


def test_non_ascii_checksum():
    with pytest.raises(
        ChecksumError, match=re.escape("ChecksumSHA256 is not valid base64")
    ):
        sha256_hex({"ChecksumSHA256": "\u00e9" * 44})


def test_wrong_length():
    short = base64.b64encode(b"abc").decode()
    with pytest.raises(
        ChecksumError, match=re.escape("ChecksumSHA256 has 3 bytes, expected 32")
    ):
        sha256_hex({"ChecksumSHA256": short})


@given(st.text(max_size=60))
def test_only_checksum_error_for_any_text(text):
    try:
        sha256_hex({"ChecksumSHA256": text})
    except ChecksumError:
        pass
