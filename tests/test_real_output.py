import hashlib

import pytest
from synthbiz.cli import main

from ledgerpipe.landing import read_table
from ledgerpipe.manifest import missing_files, parse_manifest
from ledgerpipe.schema import TABLES


@pytest.fixture(scope="module")
def batch(tmp_path_factory):
    out = tmp_path_factory.mktemp("real") / "batch"
    args = ["generate", "--seed", "1", "--months", "2", "--size", "small"]
    assert main([*args, "--format", "csv", "--out", str(out)]) == 0
    return out


def test_all_tables_read_with_expected_row_counts(batch):
    for table in TABLES:
        path = batch / f"{table}.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(read_table(handle, table))
        data = path.read_bytes()
        assert b'"' not in data
        assert data.endswith(b"\n")
        expected = data.count(b"\n") - 1
        assert len(rows) > 0
        assert len(rows) == expected


def test_manifest_matches_files_on_disk(batch):
    text = (batch / "manifest.json").read_text(encoding="utf-8")
    m = parse_manifest(text, "seed-1-small")
    assert len(m.files) > len(TABLES)
    present = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in batch.iterdir()
        if p.name != "manifest.json"
    }
    assert missing_files(m, present) == []
    first = sorted(present)[0]
    del present[first]
    assert missing_files(m, present) == [first]
