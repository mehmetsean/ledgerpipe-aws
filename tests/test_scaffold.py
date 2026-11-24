import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_synthbiz_commit_matches_data_md():
    deps = tomllib.loads(read("pyproject.toml"))["project"]["optional-dependencies"]
    pins = [d for d in deps["dev"] if d.startswith("synthbiz")]
    assert len(pins) == 1
    from_pyproject = re.search(r"@([0-9a-f]{40})$", pins[0])
    from_data = re.search(r"commit ([0-9a-f]{40})", read("DATA.md"))
    assert from_pyproject and from_data
    assert from_pyproject.group(1) == from_data.group(1)


def test_license_fields():
    data = tomllib.loads(read("pyproject.toml"))
    assert data["project"]["license"] == "LicenseRef-Proprietary"
    assert data["project"]["license-files"] == ["LICENSE"]
    assert read("LICENSE").startswith(
        "Copyright (c) 2026 Mehmet Tuzunkan. All rights reserved."
    )


def test_runtime_dependencies_are_empty():
    data = tomllib.loads(read("pyproject.toml"))
    assert data["project"]["dependencies"] == []
