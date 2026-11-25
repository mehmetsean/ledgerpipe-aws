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


def test_airflow_group_is_one_exact_pin():
    group = tomllib.loads(read("pyproject.toml"))["dependency-groups"]["airflow"]
    assert group == ["apache-airflow==3.4.0"]
    assert "airflow" not in " ".join(
        tomllib.loads(read("pyproject.toml"))["project"]["optional-dependencies"]["dev"]
    )


def test_glue39_pins_are_exact():
    group = tomllib.loads(read("pyproject.toml"))["dependency-groups"]["glue39"]
    assert len(group) >= 11
    for pin in group:
        assert re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*", pin), pin
