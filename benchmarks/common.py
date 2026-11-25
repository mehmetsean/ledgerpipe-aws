import csv
from pathlib import Path

from synthbiz.cli import main

from ledgerpipe.landing import read_table
from ledgerpipe.planting import Counts, plant
from ledgerpipe.schema import TABLES, columns

SEED = 42
PLANTED = Counts(2, 3, 2, 2, 2)


def generate(size: str, months: int, out: Path) -> Path:
    args = ["generate", "--seed", str(SEED), "--months", str(months)]
    args += ["--size", size, "--format", "csv", "--out", str(out)]
    if main(args) != 0:
        raise RuntimeError(f"synthbiz failed for {size} {months}")
    return out


def read_all(folder: Path) -> dict[str, list[dict[str, str]]]:
    tables = {}
    for name in TABLES:
        with (folder / f"{name}.csv").open("r", encoding="utf-8", newline="") as f:
            tables[name] = list(read_table(f, name))
    return tables


def write_all(tables: dict[str, list[dict[str, str]]], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        path = out / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(columns(name))
            for row in rows:
                writer.writerow([row[c] for c in columns(name)])
    return out


def planted_copy(source: Path, out: Path, seed: int = SEED) -> Path:
    planted, _ = plant(read_all(source), seed, PLANTED)
    return write_all(planted, out)
