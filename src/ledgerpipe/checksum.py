import base64
from collections.abc import Mapping

DIGEST_BYTES = 32


class ChecksumError(ValueError):
    pass


def sha256_hex(head: Mapping[str, object]) -> str:
    value = head.get("ChecksumSHA256")
    if not isinstance(value, str) or not value:
        raise ChecksumError("ChecksumSHA256 is missing")
    etag = str(head.get("ETag", "")).strip('"')
    if head.get("ChecksumType") == "COMPOSITE" or "-" in value or "-" in etag:
        raise ChecksumError("composite checksum from a multipart upload")
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        raise ChecksumError("ChecksumSHA256 is not valid base64") from None
    if len(raw) != DIGEST_BYTES:
        raise ChecksumError(f"ChecksumSHA256 has {len(raw)} bytes, expected 32")
    return raw.hex()
