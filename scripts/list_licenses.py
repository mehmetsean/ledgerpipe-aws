from __future__ import annotations

import re
import sys
from importlib.metadata import metadata
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from importlib.metadata import PackageMetadata

NAMES = [
    "pytest",
    "pytest-cov",
    "ruff",
    "mypy",
    "hypothesis",
    "moto",
    "boto3",
    "pyarrow",
    "duckdb",
    "sqlglot",
    "pandas",
]


def group_names(group: str) -> list[str]:
    text = (
        Path(__file__)
        .resolve()
        .parent.parent.joinpath("pyproject.toml")
        .read_text(encoding="utf-8")
    )
    block = re.search(group + r" = \[(.*?)\]", text, re.S)
    assert block
    return re.findall(r'"([A-Za-z0-9_.-]+)==', block.group(1))


def classifiers(info: PackageMetadata) -> list[str]:
    classes = info.get_all("Classifier") or []
    return [c.split(" :: ")[-1] for c in classes if "License ::" in c]


def show_group(group: str) -> None:
    for name in group_names(group):
        info = metadata(name)
        print(
            name,
            "| expression:",
            info.get("License-Expression"),
            "| license:",
            (info.get("License") or "None")[:60].replace("\n", " "),
            "| classifiers:",
            classifiers(info),
        )


def show_dev() -> None:
    for name in NAMES:
        info = metadata(name)
        found = info.get("License-Expression") or info.get("License")
        found = found or "; ".join(classifiers(info))
        print(name, found or "unknown")


def main(args: list[str]) -> None:
    groups = [group for group in ("glue39", "airflow") if group in args]
    for group in groups:
        print("group:", group)
        show_group(group)
    if not groups:
        show_dev()


if __name__ == "__main__":
    main(sys.argv[1:])
