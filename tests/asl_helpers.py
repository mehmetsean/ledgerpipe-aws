import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "infra" / "statemachine" / "ledgerpipe-run.asl.json.tftpl"
GOLD = ROOT / "sql" / "gold"


def gold_queries() -> str:
    items = [
        {"name": p.stem, "sql": p.read_text(encoding="utf-8")}
        for p in sorted(GOLD.glob("*.sql"))
    ]
    return json.dumps(items)


def arn(name: str) -> str:
    return f"arn:aws:lambda:us-east-1:000000000000:function:{name}"


def subs() -> dict[str, str]:
    return {
        "quality_gate_arn": arn("quality_gate"),
        "copy_to_bronze_arn": arn("copy_to_bronze"),
        "swap_silver_arn": arn("swap_silver"),
        "run_report_arn": arn("run_report"),
        "glue_job_name": "ledgerpipe-transform",
        "athena_workgroup": "ledgerpipe",
        "gold_queries": gold_queries(),
    }


def good() -> dict[str, Any]:
    return {
        "StartAt": "A",
        "States": {
            "A": {
                "Type": "Task",
                "Resource": "r",
                "Retry": [{"ErrorEquals": ["States.ALL"]}],
                "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "F"}],
                "Next": "S",
            },
            "S": {"Type": "Succeed"},
            "F": {"Type": "Fail"},
        },
    }
