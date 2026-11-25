from typing import Any

import boto3

OVERRIDES: dict[str, Any] = {}


def get_client(name: str) -> Any:
    if name in OVERRIDES:
        return OVERRIDES[name]
    return boto3.client(name)
