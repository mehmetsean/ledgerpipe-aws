import csv
import io

import pytest
import synthbiz.schema as upstream

from ledgerpipe.schema import TABLES, columns


def test_same_table_names_as_synthbiz():
    assert list(TABLES) == upstream.TABLE_NAMES


@pytest.mark.parametrize("table", upstream.TABLE_NAMES)
def test_columns_match_synthbiz(table):
    assert columns(table) == upstream.columns(table)


@pytest.mark.parametrize("table", upstream.TABLE_NAMES)
def test_keys_and_types_match_synthbiz(table):
    spec = upstream.schema_dict()["tables"][table]
    mine = TABLES[table]
    assert list(mine.primary_key) == spec["primary_key"]
    assert dict(mine.foreign_keys) == spec["foreign_keys"]
    assert [(c.name, c.type) for c in mine.columns] == [
        (c["name"], c["type"]) for c in spec["columns"]
    ]


def test_primary_keys_are_real_columns():
    for spec in TABLES.values():
        names = columns(spec.name)
        assert spec.primary_key
        assert set(spec.primary_key) <= set(names)
        assert set(spec.foreign_keys) <= set(names)
        for target in spec.foreign_keys.values():
            table, column = target.split(".")
            assert column in columns(table)


def test_columns_match_generated_csv_header(tmp_path):
    from synthbiz.cli import main

    out = tmp_path / "batch"
    code = main(
        [
            "generate",
            "--seed",
            "1",
            "--months",
            "2",
            "--size",
            "small",
            "--format",
            "csv",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert (out / "manifest.json").exists()
    for table in TABLES:
        text = (out / f"{table}.csv").read_text(encoding="utf-8")
        header = next(csv.reader(io.StringIO(text)))
        assert len(text.splitlines()) > 1
        assert header == columns(table)
