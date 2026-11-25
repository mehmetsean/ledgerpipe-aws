import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / "infra" / "modules" / "storage" / "main.tf"


def abort_rule_text() -> str:
    text = STORAGE.read_text(encoding="utf-8")
    start = text.index('id     = "abort-incomplete-uploads"')
    end = text.index('dynamic "rule"', start)
    return text[start:end]


def test_upload_cleanup_rule_has_an_empty_filter() -> None:
    assert re.search(r"filter\s*\{\s*\}", abort_rule_text())


def test_upload_cleanup_rule_has_no_prefix_or_tag() -> None:
    body = abort_rule_text()
    assert "prefix" not in body
    assert "tag" not in body


def test_upload_cleanup_rule_aborts_after_seven_days() -> None:
    assert re.search(r"days_after_initiation\s*=\s*7\b", abort_rule_text())
