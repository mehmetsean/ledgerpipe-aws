from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_pins(text: str) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        name, sep, version = line.partition("=")
        if not sep or not name or not version or name in pins:
            raise ValueError(f"bad pin line: {line!r}")
        pins[name] = version
    return pins


def first_version(text: str) -> str:
    found = re.search(r"\d+\.\d+\.\d+", text)
    return found.group(0) if found else ""


def run(command: list[str]) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=True)
    return done.stdout


def parse_tflint(text: str) -> dict[str, str]:
    ruleset = re.search(r"ruleset\.terraform \((\d+\.\d+\.\d+)", text)
    return {
        "tflint": first_version(text),
        "tflint-ruleset-terraform": ruleset.group(1) if ruleset else "",
    }


def installed_versions() -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        terraform = json.loads(run(["terraform", "version", "-json"]))
        found["terraform"] = terraform["terraform_version"]
        found.update(parse_tflint(run(["tflint", "--version"])))
        found["checkov"] = first_version(run(["checkov", "--version"]))
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"tool failed to run: {error}", file=sys.stderr)
    return found


def tflint_aws_version(text: str) -> str:
    block = re.search(r'plugin "aws" \{(.*?)\}', text, re.S)
    found = re.search(r'version\s*=\s*"([^"]+)"', block.group(1)) if block else None
    return found.group(1) if found else ""


def compare(pins: dict[str, str], found: dict[str, str]) -> list[str]:
    problems = []
    for name, want in pins.items():
        have = found.get(name, "missing")
        if have != want:
            problems.append(f"{name}: pinned {want}, installed {have}")
    return problems


def main() -> int:
    pins = read_pins((ROOT / "tools.pins").read_text(encoding="utf-8"))
    found = installed_versions()
    found["tflint-ruleset-aws"] = tflint_aws_version(
        (ROOT / ".tflint.hcl").read_text(encoding="utf-8")
    )
    problems = compare(pins, found)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
