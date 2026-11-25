import argparse
import os
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from contextlib import ExitStack
from datetime import date
from functools import partial
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bytes_scanned  # noqa: E402
import common  # noqa: E402
import pandas_baseline  # noqa: E402

from ledgerpipe.landing import read_table  # noqa: E402
from ledgerpipe.quality import CheckResult, is_blocking, run_checks  # noqa: E402
from ledgerpipe.schema import TABLES  # noqa: E402

SIZES = ("small", "medium", "large")
MONTHS = (12, 36)
RUNS = 5
QUICK = (("small", 12), ("medium", 12))
COMMANDS = (
    "make setup",
    "python benchmarks/run.py --write docs/benchmark.md",
    "python benchmarks/run.py --quick",
    "python scripts/reproduce_readme.py --check",
)


def stream_checks(folder: Path) -> list[CheckResult]:
    with ExitStack() as stack:
        tables = {}
        for name in TABLES:
            path = folder / f"{name}.csv"
            handle = stack.enter_context(path.open("r", encoding="utf-8", newline=""))
            tables[name] = read_table(handle, name)
        return run_checks(tables)


def assert_equal(first: list[CheckResult], second: list[CheckResult]) -> None:
    if len(first) != len(second):
        raise AssertionError(f"result count differs: {len(first)} and {len(second)}")
    for left, right in zip(first, second):
        if left != right:
            raise AssertionError(f"results differ: {left} and {right}")


def median_seconds(job: Callable[[], object], runs: int = RUNS) -> float:
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        job()
        times.append(time.perf_counter() - start)
    return statistics.median(times)


def peak_bytes(job: Callable[[], object]) -> int:
    tracemalloc.start()
    try:
        job()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def ratio(top: int, bottom: int) -> str:
    return f"{top / bottom:.1f}x"


def machine_line() -> str:
    return (
        f"{platform.platform()}, {os.cpu_count()} cores, "
        f"Python {platform.python_version()}, pandas {version('pandas')}, "
        f"pyarrow {version('pyarrow')}"
    )


def bytes_table(rows: list[tuple[str, int, int, int]]) -> list[str]:
    head = (
        "| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |"
    )
    lines = [head, "| --- | ---: | ---: | ---: | ---: |"]
    for view, csv_size, columns, one in rows:
        lines.append(
            f"| {view} | {csv_size} | {columns} | {one} | {ratio(csv_size, one)} |"
        )
    return lines


BYTES_NOTE = """Bytes come from Parquet metadata (compressed column chunks). Footers are
not counted, so the Parquet numbers are a lower bound. Athena's own accounting
may differ. Parquet is written by `write_parquet` with default compression,
`journal_lines` partitioned by `period`. "Parquet columns" reads only the columns
the view uses, in every period. "Parquet one period" also reads one period folder
of `journal_lines` (the last month in the data). The `period` column is in the
folder name, so it costs no bytes. Seed 42."""

TIME_NOTE = f"""The pandas baseline compares time and memory only. It is not the AWS
cost driver. Results are asserted equal before any number is written, on the data
and on a copy with planted errors. Time is the median of {RUNS} runs. Memory is
the tracemalloc peak of one run, in bytes. pandas reads every column as Python
text (dtype object) so that tracemalloc sees it, and holds all tables at once.
The stream keeps only the key sets and entry totals. tracemalloc may not see
every buffer of the pandas C parser, so the pandas peak could be understated."""


def render(
    byte_sets: list[tuple[str, int, list[tuple[str, int, int, int]]]],
    timings: list[tuple[str, int, float, float, int, int]],
) -> str:
    out = ["# Benchmark", ""]
    out += ["The bytes tables are recomputed by `scripts/reproduce_readme.py --check`."]
    out += ["The timing table is a record of one run that nothing reruns.", ""]
    out += [f"Machine: {machine_line()}. Recorded {date.today().isoformat()}.", ""]
    out += ["## Bytes scanned", "", BYTES_NOTE, ""]
    for size, months, rows in byte_sets:
        out += [f"### {size}, {months} months", ""] + bytes_table(rows) + [""]
    out += ["## Quality checks, streaming against pandas", "", TIME_NOTE, ""]
    out += ["| Size | Months | Stream s | Pandas s | Stream peak | Pandas peak |"]
    out += ["| --- | ---: | ---: | ---: | ---: | ---: |"]
    for size, months, fast, slow, small_peak, big_peak in timings:
        out.append(
            f"| {size} | {months} | {fast:.3f} | {slow:.3f} | "
            f"{small_peak} | {big_peak} |"
        )
    out += ["", "## Commands", "", "```"] + list(COMMANDS) + ["```", ""]
    return "\n".join(out)


def check_dataset(size: str, months: int, work: Path) -> Path:
    folder = common.generate(size, months, work / f"{size}-{months}" / "csv")
    assert_equal(stream_checks(folder), pandas_baseline.pandas_checks(folder))
    planted = common.planted_copy(folder, work / f"{size}-{months}" / "planted")
    streamed = stream_checks(planted)
    if not is_blocking(streamed):
        raise AssertionError("planted copy has no blocking failure")
    assert_equal(streamed, pandas_baseline.pandas_checks(planted))
    return folder


def timing_row(
    size: str, months: int, folder: Path
) -> tuple[str, int, float, float, int, int]:
    stream = partial(stream_checks, folder)
    pandas = partial(pandas_baseline.pandas_checks, folder)
    return (
        size,
        months,
        median_seconds(stream),
        median_seconds(pandas),
        peak_bytes(stream),
        peak_bytes(pandas),
    )


def run_full() -> str:
    byte_sets = []
    timings = []
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        for size in SIZES:
            for months in MONTHS:
                folder = check_dataset(size, months, work)
                silver = work / f"{size}-{months}" / "silver"
                bytes_scanned.write_silver(folder, silver)
                byte_sets.append(
                    (size, months, bytes_scanned.bytes_rows(folder, silver))
                )
                timings.append(timing_row(size, months, folder))
    return render(byte_sets, timings)


def run_quick() -> None:
    with tempfile.TemporaryDirectory() as name:
        for size, months in QUICK:
            check_dataset(size, months, Path(name))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--write", type=Path)
    args = parser.parse_args(argv)
    if args.quick:
        run_quick()
        print("quick benchmark: results equal")
        return 0
    text = run_full()
    if args.write:
        try:
            args.write.write_text(text, encoding="utf-8")
        except OSError as error:
            reason = error.strerror or type(error).__name__
            print(
                f"error: cannot write {ascii(str(args.write))}: {reason}",
                file=sys.stderr,
            )
            return 2
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
