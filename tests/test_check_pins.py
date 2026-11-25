import importlib.util
import re
from types import ModuleType

import pytest

from asl_helpers import ROOT


def load() -> ModuleType:
    path = ROOT / "scripts" / "check_pins.py"
    spec = importlib.util.spec_from_file_location("check_pins", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_read_pins_basic() -> None:
    assert load().read_pins("a=1.2.3\n\nb=4.5.6\n") == {"a": "1.2.3", "b": "4.5.6"}


@pytest.mark.parametrize("text", ["a", "a=", "=1.0.0", "a=1.0.0\na=2.0.0"])
def test_read_pins_rejects_bad_lines(text: str) -> None:
    with pytest.raises(ValueError):
        load().read_pins(text)


def test_first_version() -> None:
    module = load()
    assert module.first_version("TFLint version 0.66.0\n+ x") == "0.66.0"
    assert module.first_version("none") == ""


def test_compare_reports_only_mismatches() -> None:
    module = load()
    pins = {"a": "1.0.0", "b": "2.0.0", "c": "3.0.0"}
    problems = module.compare(pins, {"a": "1.0.0", "b": "2.0.1"})
    assert problems == ["b: pinned 2.0.0, installed 2.0.1"]


def test_empty_installed_version_is_a_mismatch() -> None:
    assert load().compare({"a": "1.0.0"}, {"a": ""}) == ["a: pinned 1.0.0, installed "]


def test_tflint_aws_version() -> None:
    module = load()
    text = (
        'plugin "terraform" {\n  version = "9.9.9"\n}\n'
        'plugin "aws" {\n  version = "0.50.0"\n}\n'
    )
    assert module.tflint_aws_version(text) == "0.50.0"
    assert module.tflint_aws_version("") == ""


def test_pins_file_matches_tflint_config() -> None:
    module = load()
    pins = module.read_pins((ROOT / "tools.pins").read_text(encoding="utf-8"))
    config = (ROOT / ".tflint.hcl").read_text(encoding="utf-8")
    assert module.tflint_aws_version(config) == pins["tflint-ruleset-aws"]
    assert set(pins) == {
        "terraform",
        "tflint",
        "tflint-ruleset-aws",
        "tflint-ruleset-terraform",
        "checkov",
    }


def test_every_skipped_checkov_id_is_explained() -> None:
    config = (ROOT / ".checkov.yaml").read_text(encoding="utf-8")
    skipped = re.findall(r"^  - (CKV2?_AWS_\d+)$", config, re.M)
    assert skipped
    assert len(skipped) == len(set(skipped))
    doc = (ROOT / "docs" / "checks.md").read_text(encoding="utf-8")
    for check in skipped:
        assert f"`{check}`" in doc
    documented = set(re.findall(r"^\| `(CKV2?_AWS_\d+)` \|", doc, re.M))
    assert documented == set(skipped)


def test_main_reports_mismatch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load()
    pins = module.read_pins((ROOT / "tools.pins").read_text(encoding="utf-8"))
    wrong = {name: "0.0.1" for name in pins}
    monkeypatch.setattr(module, "installed_versions", lambda: wrong)
    assert module.main() == 1
    assert "tflint: pinned" in capsys.readouterr().err


def test_main_passes_when_all_match(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load()
    pins = module.read_pins((ROOT / "tools.pins").read_text(encoding="utf-8"))
    monkeypatch.setattr(module, "installed_versions", lambda: dict(pins))
    assert module.main() == 0
