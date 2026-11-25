from datetime import date
from pathlib import Path

import pandas as pd

from ledgerpipe.quality import (
    NON_NEGATIVE,
    ORDER,
    SAMPLE_SIZE,
    SEVERITY,
    SHOWN,
    TIED,
    CheckResult,
)
from ledgerpipe.schema import REQUIRED_DATES, TABLES

INTEGER = r"-?[0-9]{1,18}"
PERIOD = r"[0-9]{4}-(0[1-9]|1[0-2])"
DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


def load(folder: Path) -> dict[str, pd.DataFrame]:
    frames = {}
    for name in ORDER:
        frame = pd.read_csv(
            folder / f"{name}.csv",
            dtype=object,
            keep_default_na=False,
            na_filter=False,
            encoding="utf-8",
        )
        expected = [c.name for c in TABLES[name].columns]
        if list(frame.columns) != expected:
            raise ValueError(f"{name}: header does not match the schema")
        frames[name] = frame
    return frames


def row_keys(frame: pd.DataFrame, name: str) -> pd.Series:
    key = TABLES[name].primary_key
    if len(key) == 1:
        return frame[key[0]]
    return frame[key[0]].str.cat([frame[c] for c in key[1:]], sep="|")


def tally(keys: pd.Series) -> tuple[int, tuple[str, ...]]:
    cut = keys.where(keys.str.len() <= SHOWN, keys.str[:SHOWN] + "...")
    return len(keys), tuple(sorted(set(cut)))[:SAMPLE_SIZE]


def numbers(column: pd.Series) -> tuple[pd.Series, pd.Series]:
    valid = column.str.fullmatch(INTEGER)
    return valid, pd.to_numeric(column.where(valid, "0")).astype("int64")


def entry_sums(lines: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    sums = []
    for column in ("debit_cents", "credit_cents"):
        valid, values = numbers(lines[column])
        sums.append(values[valid].groupby(lines["je_id"][valid]).sum())
    return sums[0], sums[1]


def unbalanced(debits: pd.Series, credits: pd.Series) -> pd.Series:
    both = pd.concat([debits, credits], axis=1).fillna(0)
    return pd.Series(both.index[both.iloc[:, 0] != both.iloc[:, 1]], dtype=str)


def is_real_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def bad_dates(column: pd.Series, required: bool) -> pd.Series:
    shaped = column.str.fullmatch(DATE)
    real = shaped & column.map(is_real_date).astype(bool)
    if required:
        return ~real
    return ~real & (column != "")


def failures(
    name: str, frames: dict[str, pd.DataFrame], debits: pd.Series
) -> dict[str, pd.Series]:
    frame = frames[name]
    spec = TABLES[name]
    keys = row_keys(frame, name)
    found: dict[str, list[pd.Series]] = {}

    def add(check: str, mask: pd.Series) -> None:
        found.setdefault(check, []).append(keys[mask])

    add("primary_key_not_null", (frame[list(spec.primary_key)] == "").any(axis=1))
    add("primary_key_unique", frame.duplicated(subset=list(spec.primary_key)))
    for column, target in spec.foreign_keys.items():
        parent, parent_column = target.split(".")
        add("foreign_key_resolves", ~frame[column].isin(frames[parent][parent_column]))
    ints = [c.name for c in spec.columns if c.type == "integer"]
    bad = pd.Series(False, index=frame.index)
    for column in ints:
        bad |= ~frame[column].str.fullmatch(INTEGER)
    add("integer_cents_parse", bad)
    negative = pd.Series(False, index=frame.index)
    for column in NON_NEGATIVE.get(name, ()):
        valid, values = numbers(frame[column])
        negative |= valid & (values < 0)
    add("amount_not_negative", negative)
    days = [c.name for c in spec.columns if c.type == "date"]
    if days:
        wrong = pd.Series(False, index=frame.index)
        for column in days:
            wrong |= bad_dates(frame[column], column in REQUIRED_DATES)
        add("date_parse", wrong)
    if name == "journal_lines":
        positive = pd.Series(True, index=frame.index)
        for column in ("debit_cents", "credit_cents"):
            valid, values = numbers(frame[column])
            positive &= valid & (values > 0)
        add("line_one_sided", positive)
        add("period_format", ~frame["period"].str.fullmatch(PERIOD))
    if name in TIED:
        valid, values = numbers(frame["amount_cents"])
        total = frame["je_id"].map(debits)
        add("subledger_ties_to_entry", valid & total.notna() & (values != total))
    if name == "ap_payments":
        paid = ["vendor_id", "invoice_id", "amount_cents"]
        add("duplicate_payment", frame.duplicated(subset=paid))
    return {check: pd.concat(parts) for check, parts in found.items()}


def applicable(name: str) -> list[str]:
    spec = TABLES[name]
    names = ["primary_key_not_null", "primary_key_unique"]
    if spec.foreign_keys:
        names.append("foreign_key_resolves")
    if any(c.type == "integer" for c in spec.columns):
        names.append("integer_cents_parse")
    if name in NON_NEGATIVE:
        names.append("amount_not_negative")
    if any(c.type == "date" for c in spec.columns):
        names.append("date_parse")
    if name == "journal_lines":
        names += ["line_one_sided", "period_format", "entry_balanced"]
    if name in TIED:
        names.append("subledger_ties_to_entry")
    if name == "ap_payments":
        names.append("duplicate_payment")
    return names


def pandas_checks(folder: Path) -> list[CheckResult]:
    frames = load(folder)
    debits, credits = entry_sums(frames["journal_lines"])
    results = []
    for name in ORDER:
        results.append(CheckResult("table_present", name, "error", 0, ()))
        empty = len(frames[name]) == 0
        results.append(
            CheckResult(
                "table_not_empty",
                name,
                SEVERITY["table_not_empty"],
                1 if empty else 0,
                (name,) if empty else (),
            )
        )
        found = failures(name, frames, debits)
        if name == "journal_lines":
            found["entry_balanced"] = unbalanced(debits, credits)
        for check in applicable(name):
            count, samples = tally(found[check])
            results.append(CheckResult(check, name, SEVERITY[check], count, samples))
    return results
