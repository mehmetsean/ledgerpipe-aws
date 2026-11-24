import re
import sys
from importlib.metadata import metadata
from pathlib import Path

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
]


def glue39_names() -> list[str]:
    text = (
        Path(__file__)
        .resolve()
        .parent.parent.joinpath("pyproject.toml")
        .read_text(encoding="utf-8")
    )
    block = re.search(r"glue39 = \[(.*?)\]", text, re.S)
    assert block
    return re.findall(r'"([A-Za-z0-9_.-]+)==', block.group(1))


def classifiers(info) -> list[str]:
    classes = info.get_all("Classifier") or []
    return [c.split(" :: ")[-1] for c in classes if "License ::" in c]


if "glue39" in sys.argv[1:]:
    for name in glue39_names():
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
else:
    for name in NAMES:
        info = metadata(name)
        found = info.get("License-Expression") or info.get("License")
        found = found or "; ".join(classifiers(info))
        print(name, found or "unknown")
