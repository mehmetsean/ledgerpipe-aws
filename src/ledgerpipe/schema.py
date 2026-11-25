from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

DATE_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
REQUIRED_DATES = frozenset(
    {"posting_date", "invoice_date", "due_date", "payment_date", "receipt_date"}
)


@dataclass(frozen=True)
class Column:
    name: str
    type: str


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    foreign_keys: Mapping[str, str]


TABLES: Mapping[str, TableSpec] = {
    "chart_of_accounts": TableSpec(
        name="chart_of_accounts",
        columns=(
            Column("account_id", "string"),
            Column("account_name", "string"),
            Column("account_type", "string"),
            Column("normal_balance", "string"),
            Column("role", "string"),
        ),
        primary_key=("account_id",),
        foreign_keys={},
    ),
    "journal_lines": TableSpec(
        name="journal_lines",
        columns=(
            Column("line_id", "string"),
            Column("je_id", "string"),
            Column("line_no", "integer"),
            Column("posting_date", "date"),
            Column("period", "string"),
            Column("account_id", "string"),
            Column("debit_cents", "integer"),
            Column("credit_cents", "integer"),
            Column("memo", "string"),
            Column("source_type", "string"),
            Column("source_id", "string"),
            Column("created_by", "string"),
            Column("approved_by", "string"),
        ),
        primary_key=("line_id",),
        foreign_keys={"account_id": "chart_of_accounts.account_id"},
    ),
    "vendors": TableSpec(
        name="vendors",
        columns=(
            Column("vendor_id", "string"),
            Column("vendor_name", "string"),
            Column("category", "string"),
            Column("terms_days", "integer"),
        ),
        primary_key=("vendor_id",),
        foreign_keys={},
    ),
    "ap_invoices": TableSpec(
        name="ap_invoices",
        columns=(
            Column("invoice_id", "string"),
            Column("vendor_id", "string"),
            Column("invoice_number", "string"),
            Column("invoice_date", "date"),
            Column("due_date", "date"),
            Column("amount_cents", "integer"),
            Column("expense_account_id", "string"),
            Column("je_id", "string"),
            Column("created_by", "string"),
            Column("approved_by", "string"),
        ),
        primary_key=("invoice_id",),
        foreign_keys={
            "vendor_id": "vendors.vendor_id",
            "expense_account_id": "chart_of_accounts.account_id",
            "je_id": "journal_lines.je_id",
        },
    ),
    "ap_payments": TableSpec(
        name="ap_payments",
        columns=(
            Column("payment_id", "string"),
            Column("vendor_id", "string"),
            Column("invoice_id", "string"),
            Column("payment_date", "date"),
            Column("amount_cents", "integer"),
            Column("method", "string"),
            Column("je_id", "string"),
            Column("created_by", "string"),
            Column("approved_by", "string"),
        ),
        primary_key=("payment_id",),
        foreign_keys={
            "vendor_id": "vendors.vendor_id",
            "invoice_id": "ap_invoices.invoice_id",
            "je_id": "journal_lines.je_id",
        },
    ),
    "customers": TableSpec(
        name="customers",
        columns=(
            Column("customer_id", "string"),
            Column("customer_name", "string"),
            Column("terms_days", "integer"),
        ),
        primary_key=("customer_id",),
        foreign_keys={},
    ),
    "ar_invoices": TableSpec(
        name="ar_invoices",
        columns=(
            Column("invoice_id", "string"),
            Column("customer_id", "string"),
            Column("invoice_number", "string"),
            Column("invoice_date", "date"),
            Column("due_date", "date"),
            Column("amount_cents", "integer"),
            Column("je_id", "string"),
            Column("created_by", "string"),
        ),
        primary_key=("invoice_id",),
        foreign_keys={
            "customer_id": "customers.customer_id",
            "je_id": "journal_lines.je_id",
        },
    ),
    "ar_receipts": TableSpec(
        name="ar_receipts",
        columns=(
            Column("receipt_id", "string"),
            Column("customer_id", "string"),
            Column("invoice_id", "string"),
            Column("receipt_date", "date"),
            Column("amount_cents", "integer"),
            Column("je_id", "string"),
            Column("created_by", "string"),
        ),
        primary_key=("receipt_id",),
        foreign_keys={
            "customer_id": "customers.customer_id",
            "invoice_id": "ar_invoices.invoice_id",
            "je_id": "journal_lines.je_id",
        },
    ),
    "bank_transactions": TableSpec(
        name="bank_transactions",
        columns=(
            Column("bank_txn_id", "string"),
            Column("bank_date", "date"),
            Column("amount_cents", "integer"),
            Column("ref_type", "string"),
            Column("ref_id", "string"),
        ),
        primary_key=("bank_txn_id",),
        foreign_keys={},
    ),
    "reconciling_items": TableSpec(
        name="reconciling_items",
        columns=(
            Column("month_end", "date"),
            Column("item_type", "string"),
            Column("ref_type", "string"),
            Column("ref_id", "string"),
            Column("gl_date", "date"),
            Column("bank_date", "date"),
            Column("amount_cents", "integer"),
        ),
        primary_key=("month_end", "ref_id"),
        foreign_keys={},
    ),
}


def parse_date(text: str) -> date | None:
    if not DATE_TEXT.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def columns(table: str) -> list[str]:
    return [c.name for c in TABLES[table].columns]
