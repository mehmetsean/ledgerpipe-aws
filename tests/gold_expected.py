import calendar
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date

Rows = Mapping[str, Sequence[Mapping[str, str]]]


def trial_balance(tables: Rows) -> dict[tuple[str, str], tuple[int, int, int, int]]:
    accounts = {r["account_id"]: r for r in tables["chart_of_accounts"]}
    periods = sorted({r["period"] for r in tables["journal_lines"]})
    debit: defaultdict[tuple[str, str], int] = defaultdict(int)
    credit: defaultdict[tuple[str, str], int] = defaultdict(int)
    for r in tables["journal_lines"]:
        debit[(r["account_id"], r["period"])] += int(r["debit_cents"])
        credit[(r["account_id"], r["period"])] += int(r["credit_cents"])
    out = {}
    for acc_id, acc in accounts.items():
        running = 0
        for period in periods:
            d = debit[(acc_id, period)]
            c = credit[(acc_id, period)]
            move = d - c if acc["normal_balance"] == "DEBIT" else c - d
            running += move
            out[(acc_id, period)] = (d, c, move, running)
    return out


def income(tables: Rows) -> dict[str, tuple[int, int, int]]:
    types = {r["account_id"]: r["account_type"] for r in tables["chart_of_accounts"]}
    rev: defaultdict[str, int] = defaultdict(int)
    exp: defaultdict[str, int] = defaultdict(int)
    for r in tables["journal_lines"]:
        net = int(r["debit_cents"]) - int(r["credit_cents"])
        kind = types[r["account_id"]]
        if kind == "REVENUE":
            rev[r["period"]] -= net
        if kind == "EXPENSE":
            exp[r["period"]] += net
    periods = {r["period"] for r in tables["journal_lines"]}
    return {p: (rev[p], exp[p], rev[p] - exp[p]) for p in sorted(periods)}


def month_end(period: str) -> date:
    year, month = int(period[:4]), int(period[5:])
    return date(year, month, calendar.monthrange(year, month)[1])


def bucket(days: int) -> str:
    for limit, name in [(0, "CURRENT"), (30, "DAYS_1_30"), (60, "DAYS_31_60")]:
        if days <= limit:
            return name
    return "DAYS_61_90" if days <= 90 else "OVER_90"


def aging(
    invoices: Sequence[Mapping[str, str]],
    payments: Sequence[Mapping[str, str]],
    pay_date: str,
    periods: Sequence[str],
) -> dict[tuple[date, str], tuple[int, int, str]]:
    out = {}
    for period in sorted(set(periods)):
        end = month_end(period)
        for inv in invoices:
            if date.fromisoformat(inv["invoice_date"]) > end:
                continue
            paid = sum(
                int(p["amount_cents"])
                for p in payments
                if p["invoice_id"] == inv["invoice_id"]
                and date.fromisoformat(p[pay_date]) <= end
            )
            balance = int(inv["amount_cents"]) - paid
            if balance == 0:
                continue
            days = (end - date.fromisoformat(inv["due_date"])).days
            out[(end, inv["invoice_id"])] = (balance, days, bucket(days))
    return out
