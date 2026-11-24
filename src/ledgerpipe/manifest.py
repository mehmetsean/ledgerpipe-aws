import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

BATCH_ID = re.compile(r"[a-z0-9-]{1,40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
FILE_NAME = re.compile(r"[A-Za-z_]{1,60}\.(csv|json|md|txt)")
LIMIT = 80


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class BatchManifest:
    batch_id: str
    files: Mapping[str, str]


def _short(value: str) -> str:
    if len(value) <= LIMIT:
        return value
    return value[:LIMIT] + "..."


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {_short(key)!r}")
        result[key] = value
    return result


def parse_manifest(text: str, batch_id: str) -> BatchManifest:
    if not BATCH_ID.fullmatch(batch_id):
        raise ManifestError(
            f"batch_id {_short(batch_id)!r} must match [a-z0-9-]{{1,40}}"
        )
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError) as err:
        raise ManifestError(f"manifest is not valid JSON: {err}") from err
    if not isinstance(data, dict):
        raise ManifestError("manifest must be a JSON object")
    if "files" not in data:
        raise ManifestError("manifest has no 'files' key")
    files = data["files"]
    if not isinstance(files, dict):
        raise ManifestError("manifest 'files' must be an object")
    if not files:
        raise ManifestError("manifest 'files' is empty")
    for name, digest in files.items():
        if not FILE_NAME.fullmatch(name):
            raise ManifestError(
                f"manifest file name {_short(name)!r} is not a valid file name"
            )
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ManifestError(
                f"manifest file {_short(name)!r} needs a lowercase sha256 hex digest"
            )
    return BatchManifest(batch_id=batch_id, files=dict(files))


def missing_files(m: BatchManifest, present: Mapping[str, str]) -> list[str]:
    return sorted(
        name for name, digest in m.files.items() if present.get(name) != digest
    )
