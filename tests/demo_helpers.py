import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "demo") not in sys.path:
    sys.path.insert(0, str(ROOT / "demo"))

import catalog  # noqa: E402
import flow  # noqa: E402
import report  # noqa: E402
import run_local  # noqa: E402

__all__ = ["ROOT", "catalog", "flow", "report", "run_local", "sample"]


def sample(**changes):
    base = {
        "batch_id": "demo-accepted",
        "status": "succeeded",
        "landing_status": "started",
        "execution_name": "batch-demo-accepted-0123456789ab",
        "started_at": "2026-11-25T10:00:00+00:00",
        "finished_at": "2026-11-25T10:00:02+00:00",
        "seconds": "2.000",
        "checks_run": 2,
        "blocking": 1,
        "warnings": 0,
        "error": "",
        "planted": (),
        "checks": (
            report.Check("entry_balanced", "journal_lines", "error", 2, ("JE-1",)),
            report.Check("duplicate_payment", "ap_payments", "warn", 0, ()),
        ),
        "steps": (
            report.Step("QualityGate", "quality_gate.handler with moto S3", "0.100"),
            report.Step("QualityChoice", "no task", ""),
        ),
        "row_counts": (report.RowCount("customers", "6", "6"),),
        "previews": (
            report.Preview(
                "dim_account",
                ("account_id", "account_name"),
                (("1000", "Operating Cash"),),
                11,
            ),
        ),
        "cost_label": "Estimate from a dated price file and local usage. Not a bill.",
        "cost_lines": (report.CostLine("s3_puts", "200", "request", "0.0010000000"),),
        "fixed_lines": (report.CostLine("kms_key", "1", "key-month", "1.0000000000"),),
        "run_total": "0.0010000000",
        "usage_notes": ("None of these numbers was measured on AWS.",),
        "api_calls": (("PutObject", 28),),
    }
    return report.Report(**{**base, **changes})
