from importlib.metadata import metadata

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

for name in NAMES:
    info = metadata(name)
    found = info.get("License-Expression") or info.get("License")
    if not found:
        classes = info.get_all("Classifier") or []
        found = "; ".join(c.split(" :: ")[-1] for c in classes if "License ::" in c)
    print(name, found or "unknown")
