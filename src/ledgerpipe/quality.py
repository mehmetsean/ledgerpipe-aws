import bisect
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from ledgerpipe.schema import REQUIRED_DATES, TABLES, parse_date

Severity = Literal["error", "warn"]
Rows = Iterable[Mapping[str, str]]

SAMPLE_SIZE = 5
INTEGER = re.compile(r"-?[0-9]{1,18}")
SHOWN = 80
PERIOD = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
ORDER = (
    "chart_of_accounts",
    "vendors",
    "customers",
    "journal_lines",
    "ap_invoices",
    "ap_payments",
    "ar_invoices",
    "ar_receipts",
    "bank_transactions",
    "reconciling_items",
)
NON_NEGATIVE = {
    "journal_lines": ("debit_cents", "credit_cents"),
    "ap_invoices": ("amount_cents",),
    "ap_payments": ("amount_cents",),
    "ar_invoices": ("amount_cents",),
    "ar_receipts": ("amount_cents",),
}
TIED = ("ap_invoices", "ap_payments", "ar_invoices", "ar_receipts")
SEVERITY: Mapping[str, Severity] = {
    "table_present": "error",
    "table_not_empty": "error",
    "primary_key_not_null": "error",
    "primary_key_unique": "error",
    "foreign_key_resolves": "error",
    "integer_cents_parse": "error",
    "amount_not_negative": "error",
    "date_parse": "error",
    "line_one_sided": "error",
    "period_format": "error",
    "entry_balanced": "error",
    "subledger_ties_to_entry": "error",
    "duplicate_payment": "warn",
}


class QualityError(ValueError):
    pass


@dataclass(frozen=True)
class CheckResult:
    name: str
    table: str
    severity: Severity
    failed_rows: int
    sample_ids: tuple[str, ...]


class Tally:
    def __init__(self) -> None:
        self.count = 0
        self.samples: list[str] = []

    def add(self, key: str) -> None:
        self.count += 1
        if len(key) > SHOWN:
            key = key[:SHOWN] + "..."
        if key in self.samples:
            return
        if len(self.samples) < SAMPLE_SIZE or key < self.samples[-1]:
            bisect.insort(self.samples, key)
            del self.samples[SAMPLE_SIZE:]


def _cells(row: Mapping[str, str], table: str) -> None:
    for column in TABLES[table].columns:
        if column.name not in row:
            raise QualityError(f"{table}: row has no column {column.name}")
        if not isinstance(row[column.name], str):
            raise QualityError(f"{table}: column {column.name} is not text")


def _is_int(value: str) -> bool:
    return INTEGER.fullmatch(value) is not None


def _bad_date(column: str, value: str) -> bool:
    if value == "":
        return column in REQUIRED_DATES
    return parse_date(value) is None


def _references() -> dict[str, set[str]]:
    needed: dict[str, set[str]] = defaultdict(set)
    for spec in TABLES.values():
        for target in spec.foreign_keys.values():
            parent, column = target.split(".")
            needed[parent].add(column)
    return needed


class _Run:
    def __init__(self) -> None:
        self.found: dict[tuple[str, str], Tally] = {}
        self.rows: dict[str, int] = {}
        self.keys: dict[tuple[str, str], set[str]] = {}
        self.debits: dict[str, int] = defaultdict(int)
        self.credits: dict[str, int] = defaultdict(int)
        self.wanted = _references()

    def tally(self, name: str, table: str) -> Tally:
        return self.found.setdefault((name, table), Tally())

    def table(self, table: str, rows: Rows, present: set[str]) -> None:
        spec = TABLES[table]
        integers = [c.name for c in spec.columns if c.type == "integer"]
        dates = [c.name for c in spec.columns if c.type == "date"]
        seen: set[tuple[str, ...]] = set()
        paid: set[tuple[str, str, str]] = set()
        count = 0
        for row in rows:
            count += 1
            _cells(row, table)
            parts = tuple(row[name] for name in spec.primary_key)
            key = "|".join(parts)
            if "" in parts:
                self.tally("primary_key_not_null", table).add(key)
            if parts in seen:
                self.tally("primary_key_unique", table).add(key)
            seen.add(parts)
            for column in self.wanted.get(table, ()):
                self.keys.setdefault((table, column), set()).add(row[column])
            for column, target in spec.foreign_keys.items():
                parent, parent_column = target.split(".")
                known = self.keys.get((parent, parent_column), set())
                if parent in present and row[column] not in known:
                    self.tally("foreign_key_resolves", table).add(key)
            if any(not _is_int(row[name]) for name in integers):
                self.tally("integer_cents_parse", table).add(key)
            if any(_bad_date(name, row[name]) for name in dates):
                self.tally("date_parse", table).add(key)
            for name in NON_NEGATIVE.get(table, ()):
                if _is_int(row[name]) and int(row[name]) < 0:
                    self.tally("amount_not_negative", table).add(key)
                    break
            if table == "journal_lines":
                self.line(row, key)
            if table in TIED:
                self.tie(table, row, key)
            if table == "ap_payments":
                paid_key = (row["vendor_id"], row["invoice_id"], row["amount_cents"])
                if paid_key in paid:
                    self.tally("duplicate_payment", table).add(key)
                paid.add(paid_key)
        self.rows[table] = count

    def line(self, row: Mapping[str, str], key: str) -> None:
        sides = (row["debit_cents"], row["credit_cents"])
        if all(_is_int(side) and int(side) > 0 for side in sides):
            self.tally("line_one_sided", "journal_lines").add(key)
        if not PERIOD.fullmatch(row["period"]):
            self.tally("period_format", "journal_lines").add(key)
        if _is_int(row["debit_cents"]):
            self.debits[row["je_id"]] += int(row["debit_cents"])
        if _is_int(row["credit_cents"]):
            self.credits[row["je_id"]] += int(row["credit_cents"])

    def tie(self, table: str, row: Mapping[str, str], key: str) -> None:
        entry = row["je_id"]
        if not _is_int(row["amount_cents"]) or entry not in self.debits:
            return
        if int(row["amount_cents"]) != self.debits[entry]:
            self.tally("subledger_ties_to_entry", table).add(key)

    def balance(self) -> None:
        for entry in set(self.debits) | set(self.credits):
            if self.debits[entry] != self.credits[entry]:
                self.tally("entry_balanced", "journal_lines").add(entry)


def run_checks(tables: Mapping[str, Rows]) -> list[CheckResult]:
    for name in tables:
        if name not in TABLES:
            raise QualityError(f"{name[:SHOWN]}: unknown table")
    present = {name for name in ORDER if name in tables}
    run = _Run()
    for name in ORDER:
        if name not in present:
            continue
        run.table(name, tables[name], present)
    run.balance()
    results: list[CheckResult] = []
    for name in ORDER:
        if name not in present:
            results.append(CheckResult("table_present", name, "error", 1, (name,)))
            continue
        results.append(CheckResult("table_present", name, "error", 0, ()))
        empty = run.rows[name] == 0
        results.append(_result("table_not_empty", name, 1 if empty else 0, None))
        for check in _checks_for(name):
            results.append(_result(check, name, 0, run.found.get((check, name))))
    return results


def _checks_for(table: str) -> list[str]:
    spec = TABLES[table]
    names = ["primary_key_not_null", "primary_key_unique"]
    if spec.foreign_keys:
        names.append("foreign_key_resolves")
    if any(c.type == "integer" for c in spec.columns):
        names.append("integer_cents_parse")
    if table in NON_NEGATIVE:
        names.append("amount_not_negative")
    if any(c.type == "date" for c in spec.columns):
        names.append("date_parse")
    if table == "journal_lines":
        names += ["line_one_sided", "period_format", "entry_balanced"]
    if table in TIED:
        names.append("subledger_ties_to_entry")
    if table == "ap_payments":
        names.append("duplicate_payment")
    return names


def _result(name: str, table: str, extra: int, tally: Tally | None) -> CheckResult:
    count = extra + (tally.count if tally else 0)
    samples = tuple(tally.samples) if tally else ()
    if extra and not samples:
        samples = (table,)
    return CheckResult(name, table, SEVERITY[name], count, samples)


def is_blocking(results: Sequence[CheckResult]) -> bool:
    return any(r.severity == "error" and r.failed_rows > 0 for r in results)
