import json
import sys
from pathlib import Path

from ledgerpipe.schema import TABLES

OUT = Path(__file__).resolve().parent.parent / "infra/modules/catalog/tables.json"
GLUE_TYPES = {"string": "string", "integer": "bigint", "date": "date"}
SILVER_PARTITIONS = {"journal_lines": ["period"]}


def build() -> dict[str, list[dict[str, object]]]:
    bronze = []
    silver = []
    for name, spec in TABLES.items():
        bronze_cols = [{"name": c.name, "type": "string"} for c in spec.columns]
        keys = SILVER_PARTITIONS.get(name, [])
        silver_cols = [
            {"name": c.name, "type": GLUE_TYPES[c.type]}
            for c in spec.columns
            if c.name not in keys
        ]
        key_cols = [
            {"name": c.name, "type": GLUE_TYPES[c.type]}
            for c in spec.columns
            if c.name in keys
        ]
        bronze.append({"name": name, "columns": bronze_cols, "partition_keys": []})
        silver.append(
            {"name": name, "columns": silver_cols, "partition_keys": key_cols}
        )
    return {"bronze": bronze, "silver": silver}


def main() -> int:
    text = json.dumps(build(), indent=2) + "\n"
    if "--check" in sys.argv:
        if OUT.read_text(encoding="utf-8") == text:
            return 0
        print("tables.json is out of date: run scripts/gen_catalog_tables.py")
        return 1
    OUT.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
