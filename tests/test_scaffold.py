import re
import subprocess
import sys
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


def test_airflow_group_pins_are_exact_and_not_in_dev():
    data = tomllib.loads(read("pyproject.toml"))
    group = data["dependency-groups"]["airflow"]
    names = []
    for pin in group:
        found = re.fullmatch(r"([A-Za-z0-9_.-]+)==([0-9][0-9A-Za-z.]*)", pin)
        assert found, pin
        names.append(found.group(1))
    assert names == ["apache-airflow", "pytest", "boto3"]
    dev = " ".join(data["project"]["optional-dependencies"]["dev"])
    assert "airflow" not in dev


def test_shared_fixtures_load_without_hypothesis():
    # A fresh interpreter keeps the active pytest plugins out of this import.
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['hypothesis'] = None; import conftest",
        ],
        cwd=ROOT / "tests",
        check=True,
    )


def test_makefile_constraints_tag_matches_the_airflow_pin():
    group = tomllib.loads(read("pyproject.toml"))["dependency-groups"]["airflow"]
    version = group[0].split("==")[1]
    url = re.search(r"AIRFLOW_CONSTRAINTS = (\S+)", read("Makefile"))
    assert url
    assert f"/constraints-{version}/constraints-3.12.txt" in url.group(1)
    assert url.group(1).startswith("https://raw.githubusercontent.com/apache/airflow/")


def test_makefile_names_no_machine_variable():
    assert "TZ_SCRATCH" not in read("Makefile")
    assert "AIRFLOW_VENV ?= .venv-airflow" in read("Makefile")


def test_public_files_name_no_machine_variable():
    for name in ("README.md", "docs/orchestration.md", "docs/spec.md"):
        assert "TZ_SCRATCH" not in read(name), name
    for path in (ROOT / "tests").glob("*.py"):
        if path.name != "test_scaffold.py":
            assert "TZ_SCRATCH" not in path.read_text(encoding="utf-8"), path.name


def test_glue39_pins_are_exact():
    group = tomllib.loads(read("pyproject.toml"))["dependency-groups"]["glue39"]
    assert len(group) >= 11
    for pin in group:
        assert re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*", pin), pin
