from pathlib import Path

import pyarrow.parquet as pq

from ledgerpipe.landing import read_table
from ledgerpipe.schema import TABLES
from ledgerpipe.transform import write_parquet

ACCOUNT = ("account_id", "account_name", "account_type", "normal_balance", "role")
MOVEMENT = ("account_id", "period", "debit_cents", "credit_cents")
STATEMENT_ACCOUNT = ("account_id", "account_type", "normal_balance")
VIEWS: dict[str, dict[str, tuple[str, ...]]] = {
    "dim_account": {"chart_of_accounts": ACCOUNT},
    "fct_gl_line": {
        "journal_lines": (
            "line_id",
            "je_id",
            "line_no",
            "posting_date",
            "period",
            "account_id",
            "debit_cents",
            "credit_cents",
        ),
        "chart_of_accounts": ACCOUNT,
    },
    "fct_trial_balance_monthly": {
        "journal_lines": MOVEMENT,
        "chart_of_accounts": ACCOUNT,
    },
    "rpt_income_statement_monthly": {
        "journal_lines": MOVEMENT,
        "chart_of_accounts": STATEMENT_ACCOUNT,
    },
    "rpt_balance_sheet_monthly": {
        "journal_lines": MOVEMENT,
        "chart_of_accounts": STATEMENT_ACCOUNT,
    },
    "rpt_ar_aging": {
        "journal_lines": ("period",),
        "ar_invoices": (
            "invoice_id",
            "customer_id",
            "invoice_date",
            "due_date",
            "amount_cents",
        ),
        "ar_receipts": ("invoice_id", "receipt_date", "amount_cents"),
    },
    "rpt_ap_aging": {
        "journal_lines": ("period",),
        "ap_invoices": (
            "invoice_id",
            "vendor_id",
            "invoice_date",
            "due_date",
            "amount_cents",
        ),
        "ap_payments": ("invoice_id", "payment_date", "amount_cents"),
    },
}
PARTITIONED = {"journal_lines": "period"}
HEADLINE_VIEW = "fct_trial_balance_monthly"


def csv_bytes(csv_dir: Path, view: str) -> int:
    return sum((csv_dir / f"{t}.csv").stat().st_size for t in VIEWS[view])


def write_silver(csv_dir: Path, silver_dir: Path) -> None:
    for table in TABLES:
        with (csv_dir / f"{table}.csv").open("r", encoding="utf-8", newline="") as f:
            rows = list(read_table(f, table))
        write_parquet(table, rows, silver_dir / table, PARTITIONED.get(table))


def periods(silver_dir: Path) -> list[str]:
    folders = (silver_dir / "journal_lines").glob("period=*")
    return sorted(p.name.split("=", 1)[1] for p in folders)


def column_bytes(path: Path, wanted: tuple[str, ...]) -> int:
    meta = pq.ParquetFile(path).metadata
    total = 0
    for group in range(meta.num_row_groups):
        for index in range(meta.num_columns):
            chunk = meta.row_group(group).column(index)
            if chunk.path_in_schema in wanted:
                total += chunk.total_compressed_size
    return total


def parquet_bytes(silver_dir: Path, view: str, period: str | None = None) -> int:
    total = 0
    for table, wanted in VIEWS[view].items():
        folder = silver_dir / table
        if table in PARTITIONED and period is not None:
            folder = folder / f"period={period}"
        for path in sorted(folder.rglob("*.parquet")):
            total += column_bytes(path, wanted)
    return total


def bytes_rows(csv_dir: Path, silver_dir: Path) -> list[tuple[str, int, int, int]]:
    last = periods(silver_dir)[-1]
    rows = []
    for view in VIEWS:
        rows.append(
            (
                view,
                csv_bytes(csv_dir, view),
                parquet_bytes(silver_dir, view),
                parquet_bytes(silver_dir, view, last),
            )
        )
    return rows
