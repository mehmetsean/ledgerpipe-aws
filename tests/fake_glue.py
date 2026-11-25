import copy
import json
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from botocore.validate import validate_parameters

LAYOUT = Path(__file__).resolve().parent.parent / "infra/modules/catalog/tables.json"
PAGE = 2


def silver_tables(lake):
    tables = {}
    for item in json.loads(LAYOUT.read_text(encoding="utf-8"))["silver"]:
        name = item["name"]
        tables[name] = {
            "Name": name,
            "DatabaseName": "ledger_silver",
            "CreateTime": "2026-11-25",
            "Owner": "ledgerpipe",
            "Retention": 3,
            "Description": f"silver {name}",
            "TableType": "EXTERNAL_TABLE",
            "Parameters": {"EXTERNAL": "TRUE", "classification": "parquet"},
            "PartitionKeys": [
                {"Name": k["name"], "Type": k["type"]} for k in item["partition_keys"]
            ],
            "StorageDescriptor": {
                "Location": f"s3://{lake}/silver/{name}/",
                "Columns": [
                    {"Name": c["name"], "Type": c["type"]} for c in item["columns"]
                ],
            },
        }
    return tables


class FakeGlue:
    def __init__(self, lake):
        self.model = boto3.client("glue").meta.service_model
        self.tables = silver_tables(lake)
        self.partitions = {}
        self.calls = []
        self.fail = {}

    def _enter(self, operation, args):
        shape = self.model.operation_model(operation).input_shape
        validate_parameters(args, shape)
        assert args["DatabaseName"] == "ledger_silver"
        self.calls.append((operation, args))
        if operation in self.fail:
            raise self.fail[operation]

    def writes(self):
        return [c for c in self.calls if not c[0].startswith("Get")]

    def get_table(self, **args):
        self._enter("GetTable", args)
        if args["Name"] not in self.tables:
            raise ClientError(
                {"Error": {"Code": "EntityNotFoundException"}}, "GetTable"
            )
        return {"Table": copy.deepcopy(self.tables[args["Name"]])}

    def update_table(self, **args):
        self._enter("UpdateTable", args)
        name = args["TableInput"]["Name"]
        self.tables[name] = {
            "DatabaseName": args["DatabaseName"],
            **copy.deepcopy(args["TableInput"]),
        }
        return {}

    def get_paginator(self, name):
        assert name == "get_partitions"
        return self

    def paginate(self, **args):
        self._enter("GetPartitions", args)
        items = [copy.deepcopy(p) for p in self.partitions.values()]
        return [{"Partitions": items[i : i + PAGE]} for i in range(0, len(items), PAGE)]

    def batch_create_partition(self, **args):
        self._enter("BatchCreatePartition", args)
        errors = []
        for item in args["PartitionInputList"]:
            key = item["Values"][0]
            if key in self.partitions:
                errors.append({"PartitionValues": item["Values"]})
            else:
                self.partitions[key] = copy.deepcopy(item)
        return {"Errors": errors}

    def batch_update_partition(self, **args):
        self._enter("BatchUpdatePartition", args)
        errors = []
        for entry in args["Entries"]:
            key = entry["PartitionValueList"][0]
            if key not in self.partitions:
                errors.append({"PartitionValueList": entry["PartitionValueList"]})
            else:
                self.partitions[key] = copy.deepcopy(entry["PartitionInput"])
        return {"Errors": errors}

    def locations(self):
        return {
            k: v["StorageDescriptor"]["Location"] for k, v in self.partitions.items()
        }
