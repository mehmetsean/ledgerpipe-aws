import re
from dataclasses import fields

import pytest

from bench_helpers import ROOT, common
from bench_helpers import reproduce_readme as rr
from ledgerpipe import planting, quality
from ledgerpipe.cost import load_prices

README = (ROOT / "README.md").read_text(encoding="utf-8")
LABELS = ("**Problem.** ", "**What was measured.** ", "**Result.** ")


def opening(text: str) -> list[str]:
    parts = text.split("\n\n")
    if parts[0] != "# ledgerpipe-aws":
        raise ValueError("README opening: no title")
    found = parts[1:4]
    for part, label in zip(found, LABELS):
        if not part.startswith(label):
            raise ValueError(f"README opening: missing part {label!r}")
    return found


def benchmark_cells(text: str) -> dict[str, str]:
    return dict(rr.table_cells(rr.section(text, rr.SECTION))[1:])


def phrases(text: str) -> list[str]:
    cells = benchmark_cells(text)
    mib = load_prices().athena_scan.minimum / 1048576
    assert mib == int(mib)
    kinds = len(fields(planting.Counts))
    assert kinds == len(fields(planting.Planted))
    return [
        f"Whether {len(quality.SEVERITY)} quality checks pass a clean batch",
        f"planted errors of {kinds} kinds with exact counts",
        f"a clean synthbiz seed {common.SEED} batch has no error level failure",
        "(medium size, 12 months)",
        f"CSV reads {cells[rr.LABEL_CSV]} bytes and Parquet reads"
        f" {cells[rr.LABEL_ONE]} bytes for one period, {cells[rr.HEADLINE]} less",
        f"Athena bills at least {int(mib)} MiB per query",
    ]


def problems(text: str) -> list[str]:
    body = "\n\n".join(opening(text))
    found = [p for p in phrases(text) if p not in body]
    allowed = set(re.findall(r"[0-9]+", " ".join(phrases(text))))
    for number in re.findall(r"[0-9]+", body):
        if number not in allowed:
            found.append(f"unchecked number {number}")
    return found


def test_readme_opens_with_three_parts_whose_numbers_are_pinned():
    assert problems(README) == []
    assert "On synthetic data" in opening(README)[2]


def test_sources_of_the_pins():
    quality_tests = (ROOT / "tests" / "test_quality.py").read_text(encoding="utf-8")
    assert f'"--seed", "{common.SEED}", "--months", "12"' in quality_tests
    script = (ROOT / "scripts" / "reproduce_readme.py").read_text(encoding="utf-8")
    assert '(size, months) == ("medium", 12)' in script
    assert len(quality.SEVERITY) == 13
    assert len(fields(planting.Counts)) == 5


def test_each_changed_number_in_the_opening_fails():
    body = "\n\n".join(opening(README))
    spots = list(re.finditer(r"[0-9]+", body))
    assert len(spots) >= 8
    for spot in spots:
        changed = body[: spot.start()] + "9" + spot.group() + body[spot.end() :]
        text = README.replace(body, changed)
        assert text != README
        assert problems(text) != [], spot.group()


def test_a_changed_benchmark_cell_fails_the_opening():
    row = f"| {rr.LABEL_ONE} | {benchmark_cells(README)[rr.LABEL_ONE]} |"
    assert row in README
    text = README.replace(row, f"| {rr.LABEL_ONE} | 1 |")
    assert problems(text) == [
        "CSV reads 450716 bytes and Parquet reads 1 bytes for one period, 127.5x less",
        "unchecked number 3536",
    ]


def test_a_missing_part_fails():
    text = README.replace("**What was measured.** ", "")
    message = "README opening: missing part '**What was measured.** '"
    with pytest.raises(ValueError, match=re.escape(message)):
        opening(text)
