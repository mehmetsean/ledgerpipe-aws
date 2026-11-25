import importlib.util
from types import ModuleType
from typing import Any

import pytest

from asl_helpers import ROOT


def load() -> ModuleType:
    path = ROOT / "scripts" / "list_licenses.py"
    spec = importlib.util.spec_from_file_location("list_licenses", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Info:
    def __init__(self, name: str) -> None:
        self.name = name

    def get(self, key: str) -> str | None:
        return {"License-Expression": f"expr-{self.name}"}.get(key)

    def get_all(self, key: str) -> list[str] | None:
        return ["License :: OSI Approved :: MIT License"]


def test_airflow_group_names():
    module = load()
    assert module.group_names("airflow") == ["apache-airflow", "pytest", "boto3"]
    assert "pytest" in module.group_names("glue39")
    assert "apache-airflow" not in module.group_names("glue39")


def test_main_prints_every_group_given(capsys: pytest.CaptureFixture[str]):
    module = load()
    seen: list[str] = []

    def fake(name: str) -> Any:
        seen.append(name)
        return Info(name)

    module.metadata = fake
    module.main(["airflow", "glue39"])
    out = capsys.readouterr().out
    assert "group: glue39" in out
    assert "group: airflow" in out
    assert "apache-airflow | expression: expr-apache-airflow" in out
    assert "tomli | expression: expr-tomli" in out
    assert seen.count("pytest") == 2


def test_main_without_a_group_lists_the_dev_packages(
    capsys: pytest.CaptureFixture[str],
):
    module = load()
    module.metadata = Info
    module.main([])
    out = capsys.readouterr().out
    assert "moto expr-moto" in out
    assert "group:" not in out
