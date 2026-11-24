import json
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerpipe.manifest import (
    BatchManifest,
    ManifestError,
    missing_files,
    parse_manifest,
)

GOOD = "a" * 64
OTHER = "b" * 64


def manifest_text(files):
    return json.dumps({"synthetic": True, "files": files})


def test_parses_and_ignores_other_keys():
    m = parse_manifest(manifest_text({"a.csv": GOOD}), "batch-1")
    assert m == BatchManifest(batch_id="batch-1", files={"a.csv": GOOD})


@pytest.mark.parametrize(
    "batch_id", ["", "Upper", "has_underscore", "a" * 41, "x y", "a/b"]
)
def test_bad_batch_id(batch_id):
    message = f"batch_id {batch_id!r} must match [a-z0-9-]{{1,40}}"
    with pytest.raises(ManifestError, match=re.escape(message)):
        parse_manifest(manifest_text({"a.csv": GOOD}), batch_id)


@pytest.mark.parametrize("batch_id", ["a", "a" * 40, "0-9-z"])
def test_good_batch_id_edges(batch_id):
    assert parse_manifest(manifest_text({"a.csv": GOOD}), batch_id).batch_id == batch_id


@pytest.mark.parametrize("text", ["", "{", "not json", "{'a': 1}"])
def test_bad_json(text):
    with pytest.raises(ManifestError, match=re.escape("manifest is not valid JSON: ")):
        parse_manifest(text, "b1")


def test_deeply_nested_json():
    with pytest.raises(ManifestError, match=re.escape("manifest is not valid JSON: ")):
        parse_manifest("[" * 200000, "b1")


@pytest.mark.parametrize("text", ["[]", "3", '"x"', "null", "true"])
def test_not_an_object(text):
    with pytest.raises(
        ManifestError, match=re.escape("manifest must be a JSON object")
    ):
        parse_manifest(text, "b1")


def test_missing_files_key():
    with pytest.raises(ManifestError, match=re.escape("manifest has no 'files' key")):
        parse_manifest("{}", "b1")


@pytest.mark.parametrize("files", [[], "x", 5, None])
def test_files_wrong_shape(files):
    with pytest.raises(
        ManifestError, match=re.escape("manifest 'files' must be an object")
    ):
        parse_manifest(json.dumps({"files": files}), "b1")


def test_files_empty():
    with pytest.raises(ManifestError, match=re.escape("manifest 'files' is empty")):
        parse_manifest(manifest_text({}), "b1")


@pytest.mark.parametrize(
    "digest", [5, None, ["x"], "abc", "A" * 64, "g" * 64, "a" * 65]
)
def test_bad_digest(digest):
    message = "manifest file 'a.csv' needs a lowercase sha256 hex digest"
    with pytest.raises(ManifestError, match=re.escape(message)):
        parse_manifest(manifest_text({"a.csv": digest}), "b1")


def test_missing_files_cases():
    m = BatchManifest("b1", {"a.csv": GOOD, "b.csv": GOOD, "c.csv": GOOD})
    present = {"a.csv": GOOD, "b.csv": OTHER, "extra.csv": GOOD}
    assert missing_files(m, present) == ["b.csv", "c.csv"]


def test_missing_files_all_present():
    m = BatchManifest("b1", {"a.csv": GOOD})
    assert missing_files(m, {"a.csv": GOOD}) == []


names = st.text(min_size=1, max_size=12)
digests = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
batch_ids = st.from_regex(r"[a-z0-9-]{1,40}", fullmatch=True)
file_maps = st.dictionaries(names, digests, min_size=1, max_size=10)


@given(files=file_maps, batch_id=batch_ids)
def test_parse_valid_manifest(files, batch_id):
    m = parse_manifest(json.dumps({"files": files}), batch_id)
    assert m.batch_id == batch_id
    assert dict(m.files) == files


@given(text=st.text(max_size=100), batch_id=batch_ids)
def test_random_text_raises_only_manifest_error(text, batch_id):
    try:
        parse_manifest(text, batch_id)
    except ManifestError:
        pass


@given(files=file_maps)
def test_nothing_missing_when_all_present(files):
    assert missing_files(BatchManifest("b1", files), dict(files)) == []


@given(files=file_maps)
def test_everything_missing_when_nothing_present(files):
    assert missing_files(BatchManifest("b1", files), {}) == sorted(files)


@given(files=file_maps, data=st.data())
def test_missing_is_exactly_absent_or_changed(files, data):
    names_ = sorted(files)
    dropped = set(data.draw(st.sets(st.sampled_from(names_))))
    changed = set(data.draw(st.sets(st.sampled_from(names_)))) - dropped
    present = {n: d for n, d in files.items() if n not in dropped}
    for n in changed:
        present[n] = "0" * 64 if files[n] != "0" * 64 else "1" * 64
    assert missing_files(BatchManifest("b1", files), present) == sorted(
        dropped | changed
    )
