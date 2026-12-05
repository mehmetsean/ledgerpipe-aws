import argparse
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "benchmarks"))

import bytes_scanned  # noqa: E402
import common  # noqa: E402
import run  # noqa: E402

SECTION = "## Benchmark"
ALLOWED_PROSE_NUMBERS = {"42", "12", "10"}
HEADLINE_SIZE = "medium"
HEADLINE_MONTHS = 12
HEADLINE = "CSV bytes divided by Parquet bytes, one period (headline)"
LABEL_CSV = f"CSV bytes read by {bytes_scanned.HEADLINE_VIEW}"
LABEL_ALL = "Parquet bytes, referenced columns, all periods"
LABEL_ONE = "Parquet bytes, referenced columns, one period"
LABEL_RATIO_ALL = "CSV bytes divided by Parquet bytes, all periods"


def readme_numbers(csv_size: int, columns: int, one: int) -> dict[str, str]:
    return {
        LABEL_CSV: str(csv_size),
        LABEL_ALL: str(columns),
        LABEL_ONE: str(one),
        LABEL_RATIO_ALL: run.ratio(csv_size, columns),
        HEADLINE: run.ratio(csv_size, one),
    }


def section(text: str, heading: str) -> list[str]:
    lines = text.splitlines()
    if heading not in lines:
        return []
    found = []
    for line in lines[lines.index(heading) + 1 :]:
        if line.startswith("## "):
            break
        found.append(line)
    return found


def table_cells(lines: list[str]) -> list[tuple[str, str]]:
    cells = []
    for line in lines:
        if not line.startswith("|"):
            continue
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
        if len(parts) == 2 and not set(parts[0]) <= set("-: "):
            cells.append((parts[0], parts[1]))
    return cells


def check_readme(text: str, expected: dict[str, str]) -> list[str]:
    lines = section(text, SECTION)
    if not lines:
        return [f"README has no section {SECTION!r}"]
    problems = []
    cells = table_cells(lines)[1:]
    names = [name for name, _ in cells]
    for label, value in expected.items():
        if names.count(label) != 1:
            problems.append(f"README table needs exactly one row {label!r}")
            continue
        shown = dict(cells)[label]
        if shown != value:
            problems.append(f"{label}: README has {shown}, recomputed {value}")
    for name in names:
        if name not in expected:
            problems.append(f"README table row {name!r} is not checked")
    prose = [x for x in lines if not x.startswith("|") and not x.startswith("`")]
    for number in re.findall(r"[0-9]+", "\n".join(prose)):
        if number not in ALLOWED_PROSE_NUMBERS:
            problems.append(f"README prose has the unchecked number {number}")
    return problems


def check_doc(text: str, blocks: list[str]) -> list[str]:
    problems = []
    if "## Bytes scanned" not in text or "## Quality checks" not in text:
        return ["docs/benchmark.md is missing a section"]
    if text.index("## Bytes scanned") > text.index("## Quality checks"):
        problems.append("docs/benchmark.md: the bytes table must come first")
    for block in blocks:
        if block not in text:
            problems.append(
                f"docs/benchmark.md differs from recomputed: {block[:40]!r}"
            )
    return problems


def doc_block(size: str, months: int, rows: list[tuple[str, int, int, int]]) -> str:
    lines = [f"### {size}, {months} months", ""] + run.bytes_table(rows)
    return "\n".join(lines) + "\n\n"


def recompute() -> tuple[dict[str, str], list[str]]:
    expected: dict[str, str] = {}
    blocks = []
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        for size in run.SIZES:
            for months in run.MONTHS:
                csv_dir = common.generate(size, months, work / f"{size}-{months}")
                silver = work / f"{size}-{months}-silver"
                bytes_scanned.write_silver(csv_dir, silver)
                rows = bytes_scanned.bytes_rows(csv_dir, silver)
                blocks.append(doc_block(size, months, rows))
                if (size, months) == (HEADLINE_SIZE, HEADLINE_MONTHS):
                    view = [r for r in rows if r[0] == bytes_scanned.HEADLINE_VIEW][0]
                    expected = readme_numbers(view[1], view[2], view[3])
    return expected, blocks


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--readme", type=Path, default=ROOT / "README.md")
    parser.add_argument("--doc", type=Path, default=ROOT / "docs" / "benchmark.md")
    args = parser.parse_args(argv)
    expected, blocks = recompute()
    for label, value in expected.items():
        print(f"{label}: {value}")
    readme = args.readme.read_text(encoding="utf-8")
    doc = args.doc.read_text(encoding="utf-8")
    problems = check_readme(readme, expected) + check_doc(doc, blocks)
    for problem in problems:
        print(f"FAIL {problem}")
    if problems:
        return 1
    print(f"verified {len(expected)} README numbers and {len(blocks)} doc tables")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
