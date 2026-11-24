from importlib.metadata import metadata

NAMES = ["pytest", "pytest-cov", "ruff", "mypy", "hypothesis", "moto", "boto3"]

for name in NAMES:
    info = metadata(name)
    print(name, info.get("License-Expression") or info.get("License") or "unknown")
