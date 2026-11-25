import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime

Rows = Sequence[Mapping[str, str]]
PERIOD = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


def unbalanced_entries(lines: Rows) -> list[str]:
    net: dict[str, int] = defaultdict(int)
    for row in lines:
        net[row["je_id"]] += int(row["debit_cents"]) - int(row["credit_cents"])
    return sorted(je for je, value in net.items() if value != 0)


def orphan_accounts(lines: Rows, accounts: Rows) -> list[str]:
    known = {row["account_id"] for row in accounts}
    return sorted(r["line_id"] for r in lines if r["account_id"] not in known)


def duplicate_keys(rows: Rows, key: str) -> list[str]:
    counts = Counter(row[key] for row in rows)
    return sorted(k for k, n in counts.items() if n > 1)


def bad_periods(lines: Rows) -> list[str]:
    return sorted(r["line_id"] for r in lines if not PERIOD.fullmatch(r["period"]))


def negative_amounts(rows: Rows, key: str) -> list[str]:
    return sorted(r[key] for r in rows if int(r["amount_cents"]) < 0)


def real_date(text: str) -> bool:
    if len(text) != 10 or not text.isascii():
        return False
    try:
        found = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return found.date().isoformat() == text


def two_sided_lines(lines: Rows) -> list[str]:
    return sorted(
        r["line_id"]
        for r in lines
        if int(r["debit_cents"]) > 0 and int(r["credit_cents"]) > 0
    )
