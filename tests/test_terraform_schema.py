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


def layout_differences(layout: dict) -> list[str]:
    found = []
    for layer in ("bronze", "silver"):
        tables = {t["name"]: t for t in layout[layer]}
        if sorted(tables) != sorted(schema.TABLES):
            found.append(f"{layer}: table names differ")
            continue
        for name in schema.TABLES:
            table = tables[name]
            keys = [k["name"] for k in table["partition_keys"]]
            got = [c["name"] for c in table["columns"]] + keys
            expected = schema.columns(name)
            if layer == "silver" and keys:
                expected = [c for c in expected if c not in keys] + keys
            if got != expected:
                found.append(f"{layer}/{name}: columns differ")
    return found


def test_layout_matches_the_schema():
    assert layout_differences(load_layout()) == []


def test_drop_a_column_is_reported():
    layout = load_layout()
    layout["silver"][0]["columns"].pop()
    assert layout_differences(layout) == ["silver/chart_of_accounts: columns differ"]


def test_swapping_two_columns_is_reported():
    layout = load_layout()
    cols = layout["bronze"][0]["columns"]
    cols[0], cols[1] = cols[1], cols[0]
    assert layout_differences(layout) == ["bronze/chart_of_accounts: columns differ"]


def test_dropping_a_table_is_reported():
    layout = load_layout()
    layout["bronze"].pop()
    assert layout_differences(layout) == ["bronze: table names differ"]


def test_both_layers_have_every_table():
    assert sorted(by_name("bronze")) == sorted(schema.TABLES)
    assert sorted(by_name("silver")) == sorted(schema.TABLES)
    assert len(schema.TABLES) == 10


def test_bronze_keeps_every_column_as_a_string():
    for name in schema.TABLES:
        cols = by_name("bronze")[name]["columns"]
        assert [c["name"] for c in cols] == schema.columns(name), name
        assert {c["type"] for c in cols} == {"string"}, name


def test_only_silver_journal_lines_is_partitioned_by_period():
    for layer in ("bronze", "silver"):
        for name, table in by_name(layer).items():
            keys = [k["name"] for k in table["partition_keys"]]
            if layer == "silver" and name == "journal_lines":
                assert keys == ["period"]
            else:
                assert keys == [], (layer, name)


JOURNAL_LINES = [
    "line_id",
    "je_id",
    "line_no",
    "posting_date",
    "period",
    "account_id",
    "debit_cents",
    "credit_cents",
    "memo",
    "source_type",
    "source_id",
    "created_by",
    "approved_by",
]


def test_hand_written_journal_lines_lists():
    bronze = [c["name"] for c in by_name("bronze")["journal_lines"]["columns"]]
    assert bronze == JOURNAL_LINES
    silver = by_name("silver")["journal_lines"]
    assert [c["name"] for c in silver["columns"]] == [
        c for c in JOURNAL_LINES if c != "period"
    ]
    assert silver["partition_keys"] == [{"name": "period", "type": "string"}]


def test_hand_written_ap_payments_list():
    expected = [
        "payment_id",
        "vendor_id",
        "invoice_id",
        "payment_date",
        "amount_cents",
        "method",
        "je_id",
        "created_by",
        "approved_by",
    ]
    for layer in ("bronze", "silver"):
        got = [c["name"] for c in by_name(layer)["ap_payments"]["columns"]]
        assert got == expected, layer


def types_of(name: str) -> dict[str, str]:
    table = by_name("silver")[name]
    return {c["name"]: c["type"] for c in table["columns"] + table["partition_keys"]}


def test_hand_written_silver_types_for_journal_lines():
    assert types_of("journal_lines") == {
        "line_id": "string",
        "je_id": "string",
        "line_no": "bigint",
        "posting_date": "date",
        "period": "string",
        "account_id": "string",
        "debit_cents": "bigint",
        "credit_cents": "bigint",
        "memo": "string",
        "source_type": "string",
        "source_id": "string",
        "created_by": "string",
        "approved_by": "string",
    }


def test_hand_written_silver_types_for_other_tables():
    assert types_of("ap_payments")["payment_date"] == "date"
    assert types_of("ap_payments")["amount_cents"] == "bigint"
    assert types_of("ap_payments")["method"] == "string"
    assert types_of("customers") == {
        "customer_id": "string",
        "customer_name": "string",
        "terms_days": "bigint",
    }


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
        pytest.skip(
            f"banned word check not run: {BANNED_WORDS_ENV} is not set or is not a file"
        )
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
