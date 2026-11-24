import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

BATCH_ID = re.compile(r"[a-z0-9-]{1,40}")
SHA256 = re.compile(r"[0-9a-f]{64}")


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class BatchManifest:
    batch_id: str
    files: Mapping[str, str]


def parse_manifest(text: str, batch_id: str) -> BatchManifest:
    if not BATCH_ID.fullmatch(batch_id):
        raise ManifestError(f"batch_id {batch_id!r} must match [a-z0-9-]{{1,40}}")
    try:
        data = json.loads(text)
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
        if not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise ManifestError(
                f"manifest file {name!r} needs a lowercase sha256 hex digest"
            )
    return BatchManifest(batch_id=batch_id, files=dict(files))


def missing_files(m: BatchManifest, present: Mapping[str, str]) -> list[str]:
    return sorted(
        name for name, digest in m.files.items() if present.get(name) != digest
    )
