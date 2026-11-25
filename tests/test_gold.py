from datetime import date

import pytest
import sqlglot
from sqlglot import exp
from synthbiz.cli import main

import gold_expected as expect
from gold_helpers import build, fetch, gold_files
from ledgerpipe.landing import read_table
from ledgerpipe.schema import TABLES

VIEWS = [
    "dim_account",
    "fct_gl_line",
    "fct_trial_balance_monthly",
    "rpt_income_statement_monthly",
    "rpt_balance_sheet_monthly",
    "rpt_ar_aging",
    "rpt_ap_aging",
]


def table_rows(table, lines):
    names = [c.name for c in TABLES[table].columns]
    return [dict(zip(names, line.split("|"), strict=True)) for line in lines]


def five_entries():
    jl = (
        "line_id|je_id|line_no|posting_date|period|account_id|debit_cents|credit_cents|"
        "memo|source_type|source_id|created_by|approved_by"
    ).split("|")
    rows = [
        ("L1", "JE1", "1", "2025-01-02", "2025-01", "1000", "100000", "0"),
        ("L2", "JE1", "2", "2025-01-02", "2025-01", "3000", "0", "100000"),
        ("L3", "JE2", "1", "2025-01-10", "2025-01", "1100", "50000", "0"),
        ("L4", "JE2", "2", "2025-01-10", "2025-01", "4000", "0", "50000"),
        ("L5", "JE3", "1", "2025-01-15", "2025-01", "5000", "20000", "0"),
        ("L6", "JE3", "2", "2025-01-15", "2025-01", "1000", "0", "20000"),
        ("L7", "JE4", "1", "2025-02-10", "2025-02", "1000", "30000", "0"),
        ("L8", "JE4", "2", "2025-02-10", "2025-02", "1100", "0", "30000"),
        ("L9", "JE5", "1", "2025-02-05", "2025-02", "5000", "12000", "0"),
        ("L10", "JE5", "2", "2025-02-05", "2025-02", "2000", "0", "12000"),
    ]
    jl_rows = [
        dict(zip(jl, r + ("", "MANUAL", "", "X", ""), strict=True)) for r in rows
    ]
    chart = [
        "1000|Cash|ASSET|DEBIT|CASH",
        "1100|Receivables|ASSET|DEBIT|AR_CONTROL",
        "2000|Payables|LIABILITY|CREDIT|AP_CONTROL",
        "3000|Equity|EQUITY|CREDIT|",
        "4000|Sales|REVENUE|CREDIT|",
        "5000|Costs|EXPENSE|DEBIT|",
    ]
    return {
        "chart_of_accounts": table_rows("chart_of_accounts", chart),
        "journal_lines": jl_rows,
        "ar_invoices": table_rows(
            "ar_invoices", ["ARI-1|C-1|N1|2025-01-10|2025-01-25|50000|JE2|X"]
        ),
        "ar_receipts": table_rows(
            "ar_receipts", ["ARR-1|C-1|ARI-1|2025-02-10|30000|JE4|X"]
        ),
        "ap_invoices": table_rows(
            "ap_invoices", ["API-1|V-1|N2|2025-02-05|2025-03-07|12000|5000|JE5|X|Y"]
        ),
        "ap_payments": [],
    }


def with_empty(tables):
    full = {name: [] for name in TABLES}
    full.update(tables)
    return full


@pytest.fixture(scope="module")
def fixture_con(tmp_path_factory):
    return build(with_empty(five_entries()), tmp_path_factory.mktemp("five"))


def test_hand_derived_trial_balance(fixture_con):
    sql = (
        "SELECT account_id, period, debit_cents, credit_cents, movement_cents, "
        "balance_cents FROM ledger_gold.fct_trial_balance_monthly ORDER BY 1, 2"
    )
    assert fetch(fixture_con, sql) == [
        ("1000", "2025-01", 100000, 20000, 80000, 80000),
        ("1000", "2025-02", 30000, 0, 30000, 110000),
        ("1100", "2025-01", 50000, 0, 50000, 50000),
        ("1100", "2025-02", 0, 30000, -30000, 20000),
        ("2000", "2025-01", 0, 0, 0, 0),
        ("2000", "2025-02", 0, 12000, 12000, 12000),
        ("3000", "2025-01", 0, 100000, 100000, 100000),
        ("3000", "2025-02", 0, 0, 0, 100000),
        ("4000", "2025-01", 0, 50000, 50000, 50000),
        ("4000", "2025-02", 0, 0, 0, 50000),
        ("5000", "2025-01", 20000, 0, 20000, 20000),
        ("5000", "2025-02", 12000, 0, 12000, 32000),
    ]


def test_hand_derived_gl_line(fixture_con):
    sql = "SELECT line_id, signed_cents FROM ledger_gold.fct_gl_line"
    got = dict(fetch(fixture_con, sql))
    assert len(got) == 10
    assert got["L1"] == 100000
    assert got["L2"] == 100000
    assert got["L6"] == -20000
    assert got["L8"] == -30000
    assert got["L10"] == 12000


def test_hand_derived_statements(fixture_con):
    sql = "SELECT * FROM ledger_gold.rpt_income_statement_monthly ORDER BY 1"
    assert fetch(fixture_con, sql) == [
        ("2025-01", 50000, 20000, 30000),
        ("2025-02", 0, 12000, -12000),
    ]
    sql = "SELECT * FROM ledger_gold.rpt_balance_sheet_monthly ORDER BY 1, 2"
    assert fetch(fixture_con, sql) == [
        ("2025-01", "ASSET", 130000),
        ("2025-01", "CURRENT_EARNINGS", 30000),
        ("2025-01", "EQUITY", 100000),
        ("2025-01", "LIABILITY", 0),
        ("2025-02", "ASSET", 130000),
        ("2025-02", "CURRENT_EARNINGS", 18000),
        ("2025-02", "EQUITY", 100000),
        ("2025-02", "LIABILITY", 12000),
    ]


def test_hand_derived_aging(fixture_con):
    sql = (
        "SELECT month_end, invoice_id, balance_cents, days_past_due, aging_bucket "
        "FROM ledger_gold.rpt_ar_aging ORDER BY 1"
    )
    assert fetch(fixture_con, sql) == [
        (date(2025, 1, 31), "ARI-1", 50000, 6, "DAYS_1_30"),
        (date(2025, 2, 28), "ARI-1", 20000, 34, "DAYS_31_60"),
    ]
    sql = (
        "SELECT month_end, invoice_id, balance_cents, days_past_due, aging_bucket "
        "FROM ledger_gold.rpt_ap_aging ORDER BY 1"
    )
    assert fetch(fixture_con, sql) == [
        (date(2025, 2, 28), "API-1", 12000, -7, "CURRENT"),
    ]


def test_overpaid_invoice_is_open_and_buckets_reach_every_name(tmp_path):
    tables = five_entries()
    tables["ar_invoices"] = table_rows(
        "ar_invoices",
        [
            "A1|C-1|N|2025-01-01|2025-02-28|1000|JE2|X",
            "A2|C-1|N|2024-12-01|2024-12-20|1000|JE2|X",
            "A3|C-1|N|2024-10-01|2024-11-29|1000|JE2|X",
            "A4|C-1|N|2024-06-01|2024-06-30|1000|JE2|X",
        ],
    )
    tables["ar_receipts"] = table_rows(
        "ar_receipts", ["R1|C-1|A1|2025-01-20|1500|JE4|X"]
    )
    con = build(with_empty(tables), tmp_path)
    sql = (
        "SELECT invoice_id, balance_cents, days_past_due, aging_bucket "
        "FROM ledger_gold.rpt_ar_aging WHERE month_end = DATE '2025-01-31' ORDER BY 1"
    )
    assert fetch(con, sql) == [
        ("A1", -500, -28, "CURRENT"),
        ("A2", 1000, 42, "DAYS_31_60"),
        ("A3", 1000, 63, "DAYS_61_90"),
        ("A4", 1000, 215, "OVER_90"),
    ]
    sql = (
        "SELECT balance_cents, aging_bucket FROM ledger_gold.rpt_ar_aging "
        "WHERE month_end = DATE '2025-02-28' AND invoice_id = 'A2'"
    )
    assert fetch(con, sql) == [(1000, "DAYS_61_90")]


def load_batch(batch):
    tables = {}
    for table in TABLES:
        with (batch / f"{table}.csv").open("r", encoding="utf-8", newline="") as f:
            tables[table] = list(read_table(f, table))
    return tables


@pytest.fixture(scope="module", params=[(1, "2"), (42, "4")], ids=["seed1", "seed42"])
def real(request, tmp_path_factory):
    seed, months = request.param
    root = tmp_path_factory.mktemp("real")
    args = ["generate", "--seed", str(seed), "--months", months, "--size", "small"]
    assert main([*args, "--format", "csv", "--out", str(root / "batch")]) == 0
    tables = load_batch(root / "batch")
    return tables, build(tables, root / "silver")


def test_trial_balance_matches_pure_python(real):
    tables, con = real
    want = expect.trial_balance(tables)
    sql = (
        "SELECT account_id, period, debit_cents, credit_cents, movement_cents, "
        "balance_cents FROM ledger_gold.fct_trial_balance_monthly"
    )
    got = {(a, p): (d, c, m, b) for a, p, d, c, m, b in fetch(con, sql)}
    assert len(got) > 0
    assert got == want
    assert any(v[0] > 0 for v in want.values())


def test_trial_balance_debits_equal_credits_per_period(real):
    _, con = real
    sql = (
        "SELECT period, SUM(debit_cents), SUM(credit_cents) "
        "FROM ledger_gold.fct_trial_balance_monthly GROUP BY period"
    )
    rows = fetch(con, sql)
    assert len(rows) > 0
    for _, debit, credit in rows:
        assert debit == credit


def test_income_statement_matches_pure_python(real):
    tables, con = real
    got = {
        r[0]: r[1:]
        for r in fetch(con, "SELECT * FROM ledger_gold.rpt_income_statement_monthly")
    }
    want = expect.income(tables)
    assert len(got) > 0
    assert got == want


def test_balance_sheet_balances(real):
    tables, con = real
    sql = (
        "SELECT period, account_type, balance_cents "
        "FROM ledger_gold.rpt_balance_sheet_monthly"
    )
    sheet: dict = {}
    for period, kind, cents in fetch(con, sql):
        sheet.setdefault(period, {})[kind] = cents
    assert len(sheet) > 0
    running = 0
    for period, net in expect.income(tables).items():
        running += net[2]
        row = sheet[period]
        assert set(row) == {"ASSET", "LIABILITY", "EQUITY", "CURRENT_EARNINGS"}
        assert row["CURRENT_EARNINGS"] == running
        assert (
            row["ASSET"] == row["LIABILITY"] + row["EQUITY"] + row["CURRENT_EARNINGS"]
        )


@pytest.mark.parametrize(
    ("view", "inv", "pay", "pay_date", "role"),
    [
        ("rpt_ar_aging", "ar_invoices", "ar_receipts", "receipt_date", "AR_CONTROL"),
        ("rpt_ap_aging", "ap_invoices", "ap_payments", "payment_date", "AP_CONTROL"),
    ],
)
def test_aging_matches_pure_python_and_ties_to_control(
    real, view, inv, pay, pay_date, role
):
    tables, con = real
    periods = [r["period"] for r in tables["journal_lines"]]
    want = expect.aging(tables[inv], tables[pay], pay_date, periods)
    sql = (
        "SELECT month_end, invoice_id, balance_cents, days_past_due, aging_bucket "
        f"FROM ledger_gold.{view}"
    )
    got = {(m, i): (b, d, k) for m, i, b, d, k in fetch(con, sql)}
    assert len(want) > 0
    assert got == want
    sql = (
        "SELECT period, balance_cents FROM ledger_gold.fct_trial_balance_monthly "
        f"WHERE role = '{role}'"
    )
    control = dict(fetch(con, sql))
    for period in set(periods):
        total = sum(v[0] for (m, _), v in want.items() if m == expect.month_end(period))
        assert total == control[period]


def test_gold_files_and_parse():
    files = gold_files()
    assert [f.stem.split("_", 1)[1] for f in files] == VIEWS
    for path in files:
        text = path.read_text(encoding="utf-8")
        tree = sqlglot.parse_one(
            text, read="trino", error_level=sqlglot.ErrorLevel.RAISE
        )
        assert isinstance(tree, exp.Create)
        assert tree.args["replace"] is True
        assert tree.args["kind"] == "VIEW"
        assert tree.this.name == path.stem.split("_", 1)[1]
        assert tree.sql(dialect="trino")


def test_parse_check_rejects_broken_sql():
    with pytest.raises(sqlglot.errors.ParseError):
        sqlglot.parse_one(
            "CREATE VIEW v AS SELECT FROM",
            read="trino",
            error_level=sqlglot.ErrorLevel.RAISE,
        )


def test_no_invoices_gives_empty_aging_and_full_ledger(tmp_path):
    tables = five_entries()
    for name in ["ar_invoices", "ar_receipts", "ap_invoices", "ap_payments"]:
        tables[name] = []
    con = build(with_empty(tables), tmp_path)
    assert fetch(con, "SELECT COUNT(*) FROM ledger_gold.rpt_ar_aging") == [(0,)]
    assert fetch(con, "SELECT COUNT(*) FROM ledger_gold.rpt_ap_aging") == [(0,)]
    assert fetch(con, "SELECT COUNT(*) FROM ledger_gold.fct_gl_line") == [(10,)]
    sql = "SELECT COUNT(*) FROM ledger_gold.fct_trial_balance_monthly"
    assert fetch(con, sql) == [(12,)]


KINDS = {
    "ar": ("ar_invoices", "ar_receipts", "rpt_ar_aging"),
    "ap": ("ap_invoices", "ap_payments", "rpt_ap_aging"),
}
FIVE = {"CURRENT", "DAYS_1_30", "DAYS_31_60", "DAYS_61_90", "OVER_90"}


def invoice_line(kind, inv_id, inv_date, due, amount):
    if kind == "ar":
        return f"{inv_id}|C-1|N|{inv_date}|{due}|{amount}|JE2|X"
    return f"{inv_id}|V-1|N|{inv_date}|{due}|{amount}|5000|JE2|X|Y"


def payment_line(kind, pay_id, inv_id, day, amount):
    if kind == "ar":
        return f"{pay_id}|C-1|{inv_id}|{day}|{amount}|JE4|X"
    return f"{pay_id}|V-1|{inv_id}|{day}|{amount}|ACH|JE4|X|Y"


def aging_con(kind, tmp_path, invoices, payments, tables=None):
    inv_table, pay_table, _ = KINDS[kind]
    tables = tables or five_entries()
    tables[inv_table] = table_rows(
        inv_table, [invoice_line(kind, *row) for row in invoices]
    )
    tables[pay_table] = table_rows(
        pay_table, [payment_line(kind, *row) for row in payments]
    )
    return build(with_empty(tables), tmp_path)


@pytest.mark.parametrize("kind", ["ar", "ap"])
def test_bucket_edges_in_sql(kind, tmp_path):
    edges = {
        "E0": ("2025-01-31", "CURRENT"),
        "E1": ("2025-01-30", "DAYS_1_30"),
        "E30": ("2025-01-01", "DAYS_1_30"),
        "E31": ("2024-12-31", "DAYS_31_60"),
        "E60": ("2024-12-02", "DAYS_31_60"),
        "E61": ("2024-12-01", "DAYS_61_90"),
        "E90": ("2024-11-02", "DAYS_61_90"),
        "E91": ("2024-11-01", "OVER_90"),
        "EF": ("2025-02-15", "CURRENT"),
    }
    invoices = [(k, "2024-01-01", due, 100) for k, (due, _) in edges.items()]
    con = aging_con(kind, tmp_path, invoices, [])
    sql = (
        f"SELECT invoice_id, aging_bucket FROM ledger_gold.{KINDS[kind][2]} "
        "WHERE month_end = DATE '2025-01-31'"
    )
    got = dict(fetch(con, sql))
    assert got == {k: bucket for k, (_, bucket) in edges.items()}
    assert set(got.values()) == FIVE


@pytest.mark.parametrize("kind", ["ar", "ap"])
def test_overpaid_and_month_end_payment(kind, tmp_path):
    invoices = [
        ("X1", "2025-01-01", "2025-02-28", 1000),
        ("X2", "2025-01-01", "2025-01-01", 1000),
    ]
    payments = [
        ("P1", "X1", "2025-01-31", 1500),
        ("P2", "X2", "2025-02-01", 200),
    ]
    con = aging_con(kind, tmp_path, invoices, payments)
    sql = (
        "SELECT month_end, invoice_id, balance_cents, aging_bucket "
        f"FROM ledger_gold.{KINDS[kind][2]} ORDER BY 1, 2"
    )
    assert fetch(con, sql) == [
        (date(2025, 1, 31), "X1", -500, "CURRENT"),
        (date(2025, 1, 31), "X2", 1000, "DAYS_1_30"),
        (date(2025, 2, 28), "X1", -500, "CURRENT"),
        (date(2025, 2, 28), "X2", 800, "DAYS_31_60"),
    ]


@pytest.mark.parametrize("kind", ["ar", "ap"])
def test_payment_before_invoice_date_counts(kind, tmp_path):
    invoices = [("Y1", "2025-01-20", "2025-02-20", 1000)]
    payments = [("P1", "Y1", "2025-01-10", 400)]
    con = aging_con(kind, tmp_path, invoices, payments)
    sql = (
        f"SELECT month_end, balance_cents FROM ledger_gold.{KINDS[kind][2]} ORDER BY 1"
    )
    assert fetch(con, sql)[0] == (date(2025, 1, 31), 600)


@pytest.mark.parametrize("kind", ["ar", "ap"])
def test_invoice_after_last_month_end_is_absent(kind, tmp_path):
    invoices = [("Z1", "2025-03-05", "2025-04-05", 1000)]
    con = aging_con(kind, tmp_path, invoices, [])
    assert fetch(con, f"SELECT * FROM ledger_gold.{KINDS[kind][2]}") == []


@pytest.mark.parametrize("kind", ["ar", "ap"])
def test_gap_period_has_no_month_end_row(kind, tmp_path):
    tables = five_entries()
    for row in tables["journal_lines"]:
        if row["je_id"] in ("JE4", "JE5"):
            row["period"] = "2025-03"
            row["posting_date"] = "2025-03-10"
    invoices = [("G1", "2025-01-10", "2025-01-20", 1000)]
    con = aging_con(kind, tmp_path, invoices, [], tables)
    sql = (
        f"SELECT month_end, balance_cents FROM ledger_gold.{KINDS[kind][2]} ORDER BY 1"
    )
    assert fetch(con, sql) == [(date(2025, 1, 31), 1000), (date(2025, 3, 31), 1000)]


def test_period_column_wins_over_posting_date(tmp_path):
    tables = five_entries()
    for row in tables["journal_lines"]:
        if row["je_id"] == "JE4":
            row["posting_date"] = "2025-03-01"
    con = build(with_empty(tables), tmp_path)
    sql = (
        "SELECT period, debit_cents FROM ledger_gold.fct_trial_balance_monthly "
        "WHERE account_id = '1000' ORDER BY 1"
    )
    assert fetch(con, sql) == [("2025-01", 100000), ("2025-02", 30000)]
    sql = "SELECT posting_date FROM ledger_gold.fct_gl_line WHERE line_id = 'L7'"
    assert fetch(con, sql) == [(date(2025, 3, 1),)]


def test_line_with_unknown_account_is_left_out(tmp_path):
    tables = five_entries()
    extra = dict(tables["journal_lines"][0])
    extra.update(line_id="L11", account_id="9999", debit_cents="100")
    tables["journal_lines"].append(extra)
    con = build(with_empty(tables), tmp_path)
    assert fetch(con, "SELECT COUNT(*) FROM ledger_gold.fct_gl_line") == [(10,)]
    sql = "SELECT SUM(debit_cents) FROM ledger_gold.fct_trial_balance_monthly"
    assert fetch(con, sql) == [(212000,)]


def test_extension_loading_is_off(tmp_path):
    con = build(with_empty(five_entries()), tmp_path)
    for name in ["autoload_known_extensions", "autoinstall_known_extensions"]:
        assert fetch(con, f"SELECT current_setting('{name}')") == [(False,)]
