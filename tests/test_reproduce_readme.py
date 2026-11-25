import re

from hypothesis import given, settings
from hypothesis import strategies as st

from bench_helpers import ROOT
from bench_helpers import reproduce_readme as rr

FIXTURE = (ROOT / "tests" / "fixtures" / "readme_benchmark.md").read_text(
    encoding="utf-8"
)
EXPECTED = {
    "CSV bytes read by fct_trial_balance_monthly": "450",
    "Parquet bytes, referenced columns, all periods": "30",
    "Parquet bytes, referenced columns, one period": "3",
    "CSV bytes divided by Parquet bytes, all periods": "15.0x",
    "CSV bytes divided by Parquet bytes, one period (headline)": "150.0x",
}


def test_fixture_with_right_numbers_passes():
    assert rr.check_readme(FIXTURE, EXPECTED) == []


def test_every_wrong_number_fails_and_names_its_row():
    tried = 0
    for label, value in EXPECTED.items():
        row = f"| {label} | {value} |"
        assert row in FIXTURE
        broken = FIXTURE.replace(row, f"| {label} | 999 |")
        problems = rr.check_readme(broken, EXPECTED)
        assert problems == [f"{label}: README has 999, recomputed {value}"]
        tried += 1
    assert tried == 5


def test_a_number_in_another_section_does_not_count():
    moved = FIXTURE.replace("| 450 |", "| 451 |")
    moved += "\n| CSV bytes read by fct_trial_balance_monthly | 450 |\n"
    assert len(rr.check_readme(moved, EXPECTED)) == 1


def test_missing_section_duplicate_row_and_extra_row_fail():
    assert rr.check_readme("# x\n", EXPECTED) == [
        "README has no section '## Benchmark'"
    ]
    label = "Parquet bytes, referenced columns, one period"
    row = f"| {label} | 3 |"
    twice = FIXTURE.replace(row, f"{row}\n{row}")
    assert rr.check_readme(twice, EXPECTED) == [
        f"README table needs exactly one row {label!r}"
    ]
    gone = FIXTURE.replace(row + "\n", "")
    assert rr.check_readme(gone, EXPECTED) == [
        f"README table needs exactly one row {label!r}"
    ]
    extra = FIXTURE.replace(row, f"{row}\n| Unchecked row | 5 |")
    assert rr.check_readme(extra, EXPECTED) == [
        "README table row 'Unchecked row' is not checked"
    ]


def test_new_number_in_prose_fails_but_seed_and_months_are_allowed():
    text = FIXTURE.replace("Text only.", "Text only. About 7 users.")
    assert rr.check_readme(text, EXPECTED) == [
        "README prose has the unchecked number 7"
    ]
    allowed = FIXTURE.replace("Text only.", "Seed 42, 12 months, 10 MiB.")
    assert rr.check_readme(allowed, EXPECTED) == []


def test_readme_numbers_from_hand_derived_values():
    assert rr.readme_numbers(450, 30, 3) == EXPECTED
    assert rr.readme_numbers(1, 3, 3)[rr.HEADLINE] == "0.3x"


def test_section_stops_at_the_next_heading():
    lines = rr.section(FIXTURE, "## Benchmark")
    assert "## License" not in lines
    assert "All rights reserved." not in lines
    assert rr.section(FIXTURE, "## Nothing") == []


@settings(max_examples=40)
@given(
    st.integers(1, 10**9),
    st.integers(1, 10**9),
    st.integers(1, 10**9),
    st.integers(0, 4),
)
def test_a_readme_built_from_numbers_passes_and_a_changed_one_fails(a, b, c, pick):
    expected = rr.readme_numbers(a, b, c)
    rows = "\n".join(f"| {k} | {v} |" for k, v in expected.items())
    text = f"## Benchmark\n\n| Number | Value |\n| --- | --- |\n{rows}\n"
    assert rr.check_readme(text, expected) == []
    label = list(expected)[pick]
    wrong = dict(expected)
    wrong[label] = expected[label] + "0"
    problems = rr.check_readme(text, wrong)
    assert len(problems) == 1
    assert problems[0].startswith(label + ": README has")


GOOD_DOC = "# Benchmark\n\n## Bytes scanned\n\nBLOCK-A\n\n## Quality checks\n\nlater\n"


def test_doc_check_passes_and_fails_on_a_changed_table():
    assert rr.check_doc(GOOD_DOC, ["BLOCK-A"]) == []
    problems = rr.check_doc(GOOD_DOC.replace("BLOCK-A", "BLOCK-B"), ["BLOCK-A"])
    assert problems == ["docs/benchmark.md differs from recomputed: 'BLOCK-A'"]


def test_doc_check_needs_the_bytes_table_first():
    swapped = "## Quality checks\n\nBLOCK-A\n\n## Bytes scanned\n\nx\n"
    assert rr.check_doc(swapped, ["BLOCK-A"]) == [
        "docs/benchmark.md: the bytes table must come first"
    ]
    assert rr.check_doc("# Benchmark\n", []) == [
        "docs/benchmark.md is missing a section"
    ]


def test_doc_block_layout():
    block = rr.doc_block("small", 12, [("v", 10, 4, 2)])
    assert block.startswith("### small, 12 months\n\n| View | CSV bytes |")
    assert block.endswith("| v | 10 | 4 | 2 | 5.0x |\n\n")


def test_the_real_readme_and_doc_pass(capsys):
    assert rr.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"verified 5 README numbers and 6 doc tables", out)


def test_main_fails_on_a_wrong_number(tmp_path, capsys):
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(headline) | 127.5x |" in text
    wrong = tmp_path / "README.md"
    wrong.write_text(
        text.replace("(headline) | 127.5x |", "(headline) | 128.5x |"), encoding="utf-8"
    )
    assert rr.main(["--check", "--readme", str(wrong)]) == 1
    message = "FAIL CSV bytes divided by Parquet bytes, one period (headline): "
    assert message + "README has 128.5x, recomputed 127.5x" in capsys.readouterr().out


def test_main_fails_on_a_changed_doc_table(tmp_path, capsys):
    text = (ROOT / "docs" / "benchmark.md").read_text(encoding="utf-8")
    changed = tmp_path / "benchmark.md"
    changed.write_text(
        text.replace("| dim_account | 478 |", "| dim_account | 479 |", 1)
    )
    assert rr.main(["--check", "--doc", str(changed)]) == 1
    assert "FAIL docs/benchmark.md differs from recomputed" in capsys.readouterr().out
