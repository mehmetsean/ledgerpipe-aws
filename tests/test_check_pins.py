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


def test_compare_reports_mismatch_and_missing() -> None:
    module = load()
    pins = {"a": "1.0.0", "b": "2.0.0", "c": "3.0.0"}
    problems = module.compare(pins, {"a": "1.0.0", "b": "2.0.1"})
    assert problems == [
        "b: pinned 2.0.0, installed 2.0.1",
        "c: pinned 3.0.0, installed missing",
    ]


def test_missing_installed_tool_is_a_mismatch() -> None:
    assert load().compare({"a": "1.0.0"}, {}) == ["a: pinned 1.0.0, installed missing"]


def test_parse_tflint_real_output() -> None:
    text = "TFLint version 0.66.0\n+ ruleset.terraform (0.17.0-bundled)\n"
    assert load().parse_tflint(text) == {
        "tflint": "0.66.0",
        "tflint-ruleset-terraform": "0.17.0",
    }
    assert load().parse_tflint("garbage")["tflint-ruleset-terraform"] == ""


def test_installed_versions_with_fake_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load()
    outputs = {
        "terraform": '{"terraform_version": "1.15.2"}',
        "tflint": "TFLint version 0.66.0\n+ ruleset.terraform (0.17.0-bundled)\n",
        "checkov": "3.4.11\n",
    }
    monkeypatch.setattr(module, "run", lambda command: outputs[command[0]])
    assert module.installed_versions() == {
        "terraform": "1.15.2",
        "tflint": "0.66.0",
        "tflint-ruleset-terraform": "0.17.0",
        "checkov": "3.4.11",
    }


def test_installed_versions_missing_tool(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load()

    def boom(command: list[str]) -> str:
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(module, "run", boom)
    assert module.installed_versions() == {}
    assert "tool failed to run" in capsys.readouterr().err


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
    err = capsys.readouterr().err
    for name in ("terraform", "tflint", "tflint-ruleset-terraform", "checkov"):
        assert f"{name}: pinned" in err
    assert "tflint-ruleset-aws" not in err


def test_main_passes_when_all_match(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load()
    pins = module.read_pins((ROOT / "tools.pins").read_text(encoding="utf-8"))
    monkeypatch.setattr(module, "installed_versions", lambda: dict(pins))
    assert module.main() == 0


def test_partial_version_is_not_accepted() -> None:
    assert load().compare({"a": "0.66"}, {"a": "0.66.9"}) == [
        "a: pinned 0.66, installed 0.66.9"
    ]


def test_read_pins_trims_spaces_and_crlf() -> None:
    assert load().read_pins("  a=1.0.0\r\nb=2.0.0  \r\n") == {
        "a": "1.0.0",
        "b": "2.0.0",
    }


def test_installed_versions_asks_for_the_right_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = load()
    seen: list[list[str]] = []
    outputs = {
        "terraform": '{"terraform_version": "1.15.2"}',
        "tflint": "TFLint version 0.66.0\n",
        "checkov": "3.4.11\n",
    }

    def fake(command: list[str]) -> str:
        seen.append(command)
        return outputs[command[0]]

    monkeypatch.setattr(module, "run", fake)
    module.installed_versions()
    assert seen == [
        ["terraform", "version", "-json"],
        ["tflint", "--version"],
        ["checkov", "--version"],
    ]
    outputs["checkov"] = "garbage"
    assert module.installed_versions()["checkov"] == ""


def test_run_raises_on_failed_command() -> None:
    import subprocess

    module = load()
    assert module.run(["python3", "-c", "print('x')"]) == "x\n"
    with pytest.raises(subprocess.CalledProcessError):
        module.run(["python3", "-c", "raise SystemExit(3)"])


def test_failed_tool_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    module = load()

    def boom(command: list[str]) -> str:
        raise subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(module, "run", boom)
    assert module.installed_versions() == {}
    assert "tool failed to run" in capsys.readouterr().err


def test_tflint_config_keys() -> None:
    config = (ROOT / ".tflint.hcl").read_text(encoding="utf-8")
    assert 'call_module_type = "all"' in config
    assert 'preset  = "recommended"' in config


def test_makefile_passes_tflint_config_and_fixture_must_fail() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "tflint --chdir infra --recursive --config $(TFLINT_CONFIG)" in makefile
    assert "! tflint --chdir tests/tflint_fixture" in makefile
    fixture = (ROOT / "tests" / "tflint_fixture" / "main.tf").read_text()
    assert "t99.nope" in fixture
