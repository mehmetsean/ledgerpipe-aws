import copy
import json
from pathlib import Path
from typing import Any

LAYOUT = (
    Path(__file__).resolve().parent.parent
    / "infra"
    / "modules"
    / "catalog"
    / "tables.json"
)
DATABASE = "ledger_silver"


class LocalCatalog:
    def __init__(self, lake: str) -> None:
        layout = json.loads(LAYOUT.read_text(encoding="utf-8"))
        self.tables: dict[str, dict[str, Any]] = {}
        self.partitions: dict[str, dict[str, Any]] = {}
        for item in layout["silver"]:
            name = item["name"]
            self.tables[name] = {
                "Name": name,
                "TableType": "EXTERNAL_TABLE",
                "PartitionKeys": [
                    {"Name": key["name"], "Type": key["type"]}
                    for key in item["partition_keys"]
                ],
                "StorageDescriptor": {
                    "Location": f"s3://{lake}/silver/{name}/",
                    "Columns": [
                        {"Name": column["name"], "Type": column["type"]}
                        for column in item["columns"]
                    ],
                },
            }

    def get_table(self, DatabaseName: str, Name: str) -> dict[str, Any]:
        return {"Table": copy.deepcopy(self.tables[Name])}

    def update_table(
        self, DatabaseName: str, TableInput: dict[str, Any]
    ) -> dict[str, Any]:
        self.tables[TableInput["Name"]] = copy.deepcopy(TableInput)
        return {}

    def get_paginator(self, name: str) -> "LocalCatalog":
        return self

    def paginate(self, DatabaseName: str, TableName: str) -> list[dict[str, Any]]:
        return [{"Partitions": copy.deepcopy(list(self.partitions.values()))}]

    def batch_create_partition(
        self, DatabaseName: str, TableName: str, PartitionInputList: list[Any]
    ) -> dict[str, Any]:
        for item in PartitionInputList:
            self.partitions[item["Values"][0]] = copy.deepcopy(item)
        return {"Errors": []}

    def location(self, table: str) -> str:
        return str(self.tables[table]["StorageDescriptor"]["Location"])

    def partition_locations(self) -> dict[str, str]:
        return {
            period: str(item["StorageDescriptor"]["Location"])
            for period, item in sorted(self.partitions.items())
        }
