import importlib.util
import json
import os
import unicodedata
from pathlib import Path

import pytest

from ledgerpipe import schema

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
TABLES_JSON = INFRA / "modules/catalog/tables.json"
GLUE_TYPES = {"string": "string", "integer": "bigint", "date": "date"}
INFRA_SUFFIXES = {".tf", ".hcl", ".json", ".tftpl"}
BANNED_WORDS_ENV = "LEDGERPIPE_BANNED_WORDS"


def load_layout() -> dict:
    return json.loads(TABLES_JSON.read_text(encoding="utf-8"))


def by_name(layer: str) -> dict:
    return {t["name"]: t for t in load_layout()[layer]}


def infra_files() -> list[Path]:
    skip = {".terraform"}
    return sorted(
        p
        for p in INFRA.rglob("*")
        if p.is_file()
        and p.suffix in INFRA_SUFFIXES
        and not skip.intersection(p.relative_to(INFRA).parts)
    )


def test_both_layers_have_every_table():
    assert sorted(by_name("bronze")) == sorted(schema.TABLES)
    assert sorted(by_name("silver")) == sorted(schema.TABLES)
    assert len(schema.TABLES) == 10


def test_bronze_columns_are_the_schema_columns_without_memo():
    for name in schema.TABLES:
        expected = [c for c in schema.columns(name) if c != "memo"]
        got = [c["name"] for c in by_name("bronze")[name]["columns"]]
        assert got == expected, name
        assert all(c["type"] == "string" for c in by_name("bronze")[name]["columns"])


def test_silver_columns_are_the_schema_columns_in_order():
    for name in schema.TABLES:
        table = by_name("silver")[name]
        keys = [k["name"] for k in table["partition_keys"]]
        got = [c["name"] for c in table["columns"]] + keys
        expected = schema.columns(name)
        if keys:
            expected = [c for c in expected if c not in keys] + keys
        assert got == expected, name


def test_silver_types_map_from_the_schema_types():
    for name, spec in schema.TABLES.items():
        table = by_name("silver")[name]
        types = {
            c["name"]: c["type"] for c in table["columns"] + table["partition_keys"]
        }
        for col in spec.columns:
            assert types[col.name] == GLUE_TYPES[col.type], (name, col.name)


def test_only_silver_journal_lines_is_partitioned_by_period():
    for layer in ("bronze", "silver"):
        for name, table in by_name(layer).items():
            keys = [k["name"] for k in table["partition_keys"]]
            if layer == "silver" and name == "journal_lines":
                assert keys == ["period"]
            else:
                assert keys == [], (layer, name)


def test_hand_derived_journal_lines_lists():
    bronze = [c["name"] for c in by_name("bronze")["journal_lines"]["columns"]]
    assert bronze == [
        "line_id",
        "je_id",
        "line_no",
        "posting_date",
        "period",
        "account_id",
        "debit_cents",
        "credit_cents",
        "source_type",
        "source_id",
        "created_by",
        "approved_by",
    ]
    silver = by_name("silver")["journal_lines"]
    assert [c["name"] for c in silver["columns"]][:5] == [
        "line_id",
        "je_id",
        "line_no",
        "posting_date",
        "account_id",
    ]
    assert silver["partition_keys"] == [{"name": "period", "type": "string"}]
    assert {"name": "debit_cents", "type": "bigint"} in silver["columns"]


def test_json_file_matches_the_generator():
    path = ROOT / "scripts/gen_catalog_tables.py"
    spec = importlib.util.spec_from_file_location("gen_catalog_tables", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.build() == load_layout()
    assert (
        TABLES_JSON.read_text(encoding="utf-8")
        == json.dumps(module.build(), indent=2) + "\n"
    )


def test_drift_is_detected():
    drifted = load_layout()
    drifted["silver"][0]["columns"].pop()
    expected = [c.name for c in schema.TABLES["chart_of_accounts"].columns]
    got = [c["name"] for c in drifted["silver"][0]["columns"]]
    assert got != expected


def test_infra_files_are_found():
    names = {p.name for p in infra_files()}
    assert {"main.tf", "versions.tf", "tables.json", ".terraform.lock.hcl"} <= names
    assert any(p.suffix == ".tftpl" for p in infra_files())


def find_dashes(text: str) -> list[str]:
    return [c for c in text if ord(c) > 127 and unicodedata.category(c) == "Pd"]


def test_no_dash_characters_in_infra_files():
    checked = 0
    for path in infra_files():
        found = find_dashes(path.read_text(encoding="utf-8"))
        assert found == [], (path, found)
        checked += 1
    assert checked >= 20


def test_dash_finder_sees_long_dashes_and_not_hyphens():
    sample = "a-b" + chr(0x2013) + "c" + chr(0x2014)
    assert find_dashes(sample) == [chr(0x2013), chr(0x2014)]
    assert find_dashes("a-b--c") == []


def banned_words() -> list[str]:
    path = os.environ.get(BANNED_WORDS_ENV)
    if not path or not Path(path).is_file():
        pytest.skip(f"{BANNED_WORDS_ENV} is not set")
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [w.strip().lower() for w in lines if w.strip()]


def find_banned(text: str, words: list[str]) -> list[str]:
    lowered = text.lower()
    return [w for w in words if w in lowered]


def test_no_banned_word_in_infra_files():
    words = banned_words()
    assert words
    for path in infra_files():
        found = find_banned(path.read_text(encoding="utf-8"), words)
        assert found == [], (path, found)


def test_banned_word_finder_uses_the_list_it_is_given():
    words = banned_words()
    sample = f"a {words[0].upper()} b"
    assert find_banned(sample, words) == [words[0]]
    assert find_banned("plain text", words) == []
