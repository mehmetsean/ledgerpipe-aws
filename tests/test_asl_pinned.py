import json
import re
from pathlib import Path
from typing import Any

from asl_helpers import arn, gold_queries, real_definition

ROOT = Path(__file__).resolve().parents[1]
COMPUTE = ROOT / "infra" / "modules" / "compute" / "main.tf"

LAMBDA_RETRY = [
    {
        "ErrorEquals": [
            "Lambda.ServiceException",
            "Lambda.AWSLambdaException",
            "Lambda.SdkClientException",
            "Lambda.TooManyRequestsException",
        ],
        "IntervalSeconds": 2,
        "MaxAttempts": 3,
        "BackoffRate": 2.0,
    }
]

TO_REPORT_FAILED = [
    {
        "ErrorEquals": ["States.ALL"],
        "ResultPath": "$.error",
        "Next": "ReportFailed",
    }
]

BATCH = {
    "batch_id.$": "$.batch_id",
    "landing_bucket.$": "$.landing_bucket",
    "report_bucket.$": "$.report_bucket",
}


def report(status: str, counts: dict[str, Any]) -> dict[str, Any]:
    return {
        "batch_id.$": "$.batch_id",
        "status": status,
        "report_bucket.$": "$.report_bucket",
        "started_at.$": "$$.Execution.StartTime",
        "finished_at.$": "$$.State.EnteredTime",
        **counts,
    }


def lambda_task(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "Type": "Task",
        "Resource": "arn:aws:states:::lambda:invoke",
        "Parameters": {"FunctionName": arn(name), "Payload": payload},
        "TimeoutSeconds": 300,
        "Retry": LAMBDA_RETRY,
    }


EXPECTED_STATES: dict[str, Any] = {
    "QualityGate": {
        **lambda_task("quality_gate", BATCH),
        "Catch": TO_REPORT_FAILED,
        "Next": "QualityChoice",
        "ResultSelector": {
            "passed.$": "$.Payload.passed",
            "counts.$": "$.Payload.counts",
        },
        "ResultPath": "$.quality",
    },
    "QualityChoice": {
        "Type": "Choice",
        "Choices": [
            {
                "Variable": "$.quality.passed",
                "BooleanEquals": True,
                "Next": "CopyToBronze",
            }
        ],
        "Default": "ReportRejected",
    },
    "ReportRejected": {
        **lambda_task(
            "run_report", report("rejected", {"counts.$": "$.quality.counts"})
        ),
        "Catch": TO_REPORT_FAILED,
        "Next": "Rejected",
        "ResultPath": "$.report",
        "ResultSelector": {"report_key.$": "$.Payload.report_key"},
    },
    "Rejected": {
        "Type": "Fail",
        "Error": "BatchRejected",
        "Cause": (
            "An error-level quality check failed. "
            "The batch was copied to the rejected prefix."
        ),
    },
    "CopyToBronze": {
        **lambda_task("copy_to_bronze", BATCH),
        "Catch": TO_REPORT_FAILED,
        "Next": "Transform",
        "ResultSelector": {"copied.$": "$.Payload"},
        "ResultPath": "$.bronze",
    },
    "Transform": {
        "Type": "Task",
        "Resource": "arn:aws:states:::glue:startJobRun.sync",
        "Parameters": {
            "JobName": "ledgerpipe-transform",
            "Arguments": {
                "--batch_id.$": "$.batch_id",
                "--landing_bucket.$": "$.landing_bucket",
                "--report_bucket.$": "$.report_bucket",
            },
        },
        "TimeoutSeconds": 3600,
        "Retry": [
            {
                "ErrorEquals": ["Glue.ConcurrentRunsExceededException"],
                "IntervalSeconds": 30,
                "MaxAttempts": 3,
                "BackoffRate": 2.0,
            }
        ],
        "Catch": TO_REPORT_FAILED,
        "ResultPath": "$.transform",
        "Next": "SwapSilver",
    },
    "SwapSilver": {
        **lambda_task("swap_silver", BATCH),
        "Catch": TO_REPORT_FAILED,
        "Next": "GoldQueries",
        "ResultSelector": {"swapped.$": "$.Payload"},
        "ResultPath": "$.swap",
    },
    "GoldQueries": {
        "Type": "Pass",
        "Result": json.loads(gold_queries()),
        "ResultPath": "$.gold_queries",
        "Next": "CreateViews",
    },
    "CreateViews": {
        "Type": "Map",
        "ItemsPath": "$.gold_queries",
        "MaxConcurrency": 1,
        "ItemProcessor": {
            "ProcessorConfig": {"Mode": "INLINE"},
            "StartAt": "CreateView",
            "States": {
                "CreateView": {
                    "Type": "Task",
                    "Resource": "arn:aws:states:::athena:startQueryExecution.sync",
                    "Parameters": {
                        "QueryString.$": "$.sql",
                        "WorkGroup": "ledgerpipe",
                    },
                    "TimeoutSeconds": 300,
                    "Retry": [
                        {
                            "ErrorEquals": ["Athena.TooManyRequestsException"],
                            "IntervalSeconds": 5,
                            "MaxAttempts": 3,
                            "BackoffRate": 2.0,
                        }
                    ],
                    "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "ViewFailed"}],
                    "Next": "ViewCreated",
                },
                "ViewCreated": {"Type": "Succeed"},
                "ViewFailed": {
                    "Type": "Fail",
                    "Error": "ViewFailed",
                    "Cause": "Athena did not create a gold view.",
                },
            },
        },
        "ResultPath": "$.views",
        "Catch": TO_REPORT_FAILED,
        "Next": "ReportSucceeded",
    },
    "ReportSucceeded": {
        **lambda_task(
            "run_report", report("succeeded", {"counts.$": "$.quality.counts"})
        ),
        "Catch": TO_REPORT_FAILED,
        "Next": "Succeeded",
        "ResultPath": "$.report",
        "ResultSelector": {"report_key.$": "$.Payload.report_key"},
    },
    "Succeeded": {"Type": "Succeed"},
    "ReportFailed": {
        **lambda_task("run_report", report("failed", {"counts": None})),
        "Catch": [
            {
                "ErrorEquals": ["States.ALL"],
                "ResultPath": "$.report_error",
                "Next": "RunFailed",
            }
        ],
        "Next": "RunFailed",
        "ResultPath": "$.report",
        "ResultSelector": {"report_key.$": "$.Payload.report_key"},
    },
    "RunFailed": {
        "Type": "Fail",
        "Error": "RunFailed",
        "Cause": "A task failed. The run report was written when possible.",
    },
}

EXPECTED = {
    "Comment": "ledgerpipe-run. Synthetic data. Decision support only.",
    "StartAt": "QualityGate",
    "States": EXPECTED_STATES,
}


def canonical(value: Any) -> str:
    return json.dumps(value, indent=1, sort_keys=True)


def test_rendered_definition_matches_the_pinned_copy() -> None:
    assert canonical(real_definition()) == canonical(EXPECTED)


def test_every_state_matches_the_pinned_copy() -> None:
    got = real_definition()["States"]
    assert list(got) == list(EXPECTED_STATES)
    for name, state in EXPECTED_STATES.items():
        assert canonical(got[name]) == canonical(state), name


def glue_job_timeout_minutes() -> int:
    text = COMPUTE.read_text(encoding="utf-8")
    match = re.search(
        r'^resource "aws_glue_job" "transform" \{\n(.*?)^\}', text, re.S | re.M
    )
    assert match
    found = re.findall(r"^  timeout\s+= (\d+)$", match.group(1), re.M)
    assert len(found) == 1
    return int(found[0])


def test_transform_waits_as_long_as_the_glue_job_may_run() -> None:
    transform = real_definition()["States"]["Transform"]
    assert transform["TimeoutSeconds"] == glue_job_timeout_minutes() * 60
