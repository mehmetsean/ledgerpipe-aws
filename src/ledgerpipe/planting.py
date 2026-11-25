import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

Row = dict[str, str]
Tables = dict[str, list[Row]]

ORPHAN_ACCOUNT = "ORPHAN-0"
BAD_PERIOD = "2025-13"
NEEDED = ("journal_lines", "customers", "ap_invoices")


class PlantingError(ValueError):
    pass


@dataclass(frozen=True)
class Counts:
    unbalanced: int = 1
    orphan_fk: int = 1
    duplicate_pk: int = 1
    bad_period: int = 1
    negative_cents: int = 1


@dataclass(frozen=True)
class Planted:
    unbalanced: tuple[str, ...]
    orphan_fk: tuple[str, ...]
    duplicate_pk: tuple[str, ...]
    bad_period: tuple[str, ...]
    negative_cents: tuple[str, ...]


def _cents(row: Row, column: str, table: str) -> int:
    try:
        return int(row[column])
    except (KeyError, ValueError):
        raise PlantingError(f"{table}: bad {column} in a source row") from None


def _pick(rng: random.Random, pool: list[str], count: int, what: str) -> list[str]:
    if count < 0:
        raise PlantingError(f"{what}: count must not be negative")
    if count > len(pool):
        raise PlantingError(f"{what}: need {count}, only {len(pool)} candidates")
    return rng.sample(pool, count)


def _unbalance(rng: random.Random, lines: list[Row], count: int) -> list[Row]:
    first: dict[str, Row] = {}
    for row in lines:
        if _cents(row, "credit_cents", "journal_lines") == 0:
            first.setdefault(row["je_id"], row)
    ids = _pick(rng, sorted(first), count, "unbalanced")
    rows = [first[je_id] for je_id in ids]
    for row in rows:
        row["debit_cents"] = str(_cents(row, "debit_cents", "journal_lines") + 1)
    return rows


def _split_lines(
    rng: random.Random, lines: list[Row], skip: set[str], counts: Counts
) -> tuple[list[str], list[str]]:
    if counts.orphan_fk < 0 or counts.bad_period < 0:
        raise PlantingError("orphan_fk and bad_period: count must not be negative")
    pool = sorted(r["line_id"] for r in lines if r["line_id"] not in skip)
    total = counts.orphan_fk + counts.bad_period
    ids = _pick(rng, pool, total, "orphan_fk and bad_period")
    return ids[: counts.orphan_fk], ids[counts.orphan_fk :]


def plant(
    tables: Mapping[str, Sequence[Mapping[str, str]]],
    seed: int,
    counts: Counts = Counts(),
) -> tuple[Tables, Planted]:
    for name in NEEDED:
        if name not in tables:
            raise PlantingError(f"{name}: table is missing")
    rng = random.Random(seed)
    out: Tables = {n: [dict(r) for r in rows] for n, rows in tables.items()}
    lines = out["journal_lines"]
    if any(r["account_id"] == ORPHAN_ACCOUNT for r in lines):
        raise PlantingError("journal_lines: source already has the orphan account")
    changed = _unbalance(rng, lines, counts.unbalanced)
    unbalanced = tuple(sorted(r["je_id"] for r in changed))
    skip = {r["line_id"] for r in changed}
    orphan_ids, period_ids = _split_lines(rng, lines, skip, counts)
    by_id = {r["line_id"]: r for r in lines}
    for line_id in orphan_ids:
        by_id[line_id]["account_id"] = ORPHAN_ACCOUNT
    for line_id in period_ids:
        by_id[line_id]["period"] = BAD_PERIOD
    customers = out["customers"]
    ids = sorted(r["customer_id"] for r in customers)
    keys = _pick(rng, ids, counts.duplicate_pk, "duplicate_pk")
    originals = {r["customer_id"]: r for r in customers}
    customers.extend(dict(originals[key]) for key in keys)
    invoices = out["ap_invoices"]
    positive = [r for r in invoices if _cents(r, "amount_cents", "ap_invoices") > 0]
    names = sorted(r["invoice_id"] for r in positive)
    negative = _pick(rng, names, counts.negative_cents, "negative_cents")
    for row in positive:
        if row["invoice_id"] in negative:
            row["amount_cents"] = "-" + row["amount_cents"]
    planted = Planted(
        unbalanced,
        tuple(sorted(orphan_ids)),
        tuple(sorted(keys)),
        tuple(sorted(period_ids)),
        tuple(sorted(negative)),
    )
    return out, planted
