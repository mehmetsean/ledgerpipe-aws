import re
from dataclasses import fields

import pytest

from bench_helpers import ROOT, bytes_scanned
from bench_helpers import reproduce_readme as rr
from ledgerpipe import planting, quality
from ledgerpipe.cost import load_prices
from test_quality import CLEAN_MONTHS, CLEAN_SEED, CLEAN_SIZE

README = (ROOT / "README.md").read_text(encoding="utf-8")
LABELS = ("**Problem.** ", "**What was measured.** ", "**Result.** ")
WORDS = (CLEAN_SIZE, rr.HEADLINE_SIZE, bytes_scanned.HEADLINE_VIEW, "MB", "MiB")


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
    athena = load_prices().athena_scan
    mib = athena.minimum / 1048576
    assert mib == int(mib)
    page = re.match(r"([0-9]+) MB minimum ", athena.note)
    assert page
    errors = [n for n, level in quality.SEVERITY.items() if level == "error"]
    kinds = len(fields(planting.Counts))
    assert kinds == len(fields(planting.Planted))
    return [
        f"Whether the {len(errors)} error level quality checks pass a clean batch",
        f"planted errors of {kinds} kinds with exact counts",
        f"a clean synthbiz seed {CLEAN_SEED} batch ({CLEAN_SIZE} size,"
        f" {CLEAN_MONTHS} months) has no error level failure",
        f"For `{bytes_scanned.HEADLINE_VIEW}` ({rr.HEADLINE_SIZE} size,"
        f" {rr.HEADLINE_MONTHS} months), CSV reads {cells[rr.LABEL_CSV]} bytes"
        f" for all periods and Parquet reads {cells[rr.LABEL_ONE]} bytes"
        f" for one period, {cells[rr.HEADLINE]} less",
        f"[Athena pricing page]({athena.source}) states a {page.group(1)} MB"
        f" minimum per query, which the cost model takes as {int(mib)} MiB",
    ]


def problems(text: str) -> list[str]:
    body = " ".join("\n\n".join(opening(text)).split())
    found = [p for p in phrases(text) if p not in body]
    allowed = set(re.findall(r"[0-9]+", " ".join(phrases(text))))
    for number in re.findall(r"[0-9]+", body):
        if number not in allowed:
            found.append(f"unchecked number {number}")
    return found


def test_readme_opens_with_three_parts_whose_literals_are_pinned():
    assert problems(README) == []
    assert "On synthetic data" in opening(README)[2]


def test_hand_derived_values_of_the_pins():
    errors = [n for n, level in quality.SEVERITY.items() if level == "error"]
    assert len(errors) == 12
    assert [n for n in quality.SEVERITY if n not in errors] == ["duplicate_payment"]
    assert len(fields(planting.Counts)) == 5
    assert (CLEAN_SEED, CLEAN_MONTHS, CLEAN_SIZE) == (42, 12, "small")
    assert (rr.HEADLINE_SIZE, rr.HEADLINE_MONTHS) == ("medium", 12)
    assert bytes_scanned.HEADLINE_VIEW == "fct_trial_balance_monthly"


def spots(body: str) -> list[tuple[int, int]]:
    found = [m.span() for m in re.finditer(r"[0-9]+", body)]
    for word in WORDS:
        found += [m.span() for m in re.finditer(rf"\b{re.escape(word)}\b", body)]
    return found


def test_each_changed_literal_in_the_opening_fails():
    body = "\n\n".join(opening(README))
    places = spots(body)
    assert len(places) >= 14
    for start, end in places:
        changed = body[:start] + "9" + body[start:end] + "x" + body[end:]
        text = README.replace(body, changed)
        assert text != README
        assert problems(text) != [], body[start:end]


def test_a_changed_benchmark_cell_fails_the_opening():
    row = f"| {rr.LABEL_ONE} | {benchmark_cells(README)[rr.LABEL_ONE]} |"
    assert row in README
    text = README.replace(row, f"| {rr.LABEL_ONE} | 1 |")
    assert len(problems(text)) == 2
    assert problems(text)[1] == "unchecked number 3536"


def test_a_missing_part_fails():
    text = README.replace("**What was measured.** ", "")
    message = "README opening: missing part '**What was measured.** '"
    with pytest.raises(ValueError, match=re.escape(message)):
        opening(text)
