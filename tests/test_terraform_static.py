import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / "infra" / "modules" / "storage" / "main.tf"
ROOT_MAIN = ROOT / "infra" / "main.tf"


def abort_rule_text() -> str:
    text = STORAGE.read_text(encoding="utf-8")
    start = text.index('id     = "abort-incomplete-uploads"')
    end = text.index('dynamic "rule"', start)
    return text[start:end]


def test_upload_cleanup_rule_has_an_empty_filter() -> None:
    assert re.search(r"filter\s*\{\s*\}", abort_rule_text())


def test_upload_cleanup_rule_has_no_prefix_or_tag() -> None:
    body = abort_rule_text()
    assert "prefix" not in body
    assert "tag" not in body


def test_upload_cleanup_rule_aborts_after_seven_days() -> None:
    assert re.search(r"days_after_initiation\s*=\s*7\b", abort_rule_text())


def module_arguments(name: str) -> dict[str, str]:
    text = ROOT_MAIN.read_text(encoding="utf-8")
    match = re.search(rf'^module "{name}" \{{\n(.*?)^\}}', text, re.S | re.M)
    assert match
    found = re.findall(r"^\s+(\w+)\s+= (.+)$", match.group(1), re.M)
    return {key: value.strip() for key, value in found}


EXPECTED_WIRING = {
    "storage": {
        "source": '"./modules/storage"',
        "bucket_prefix": "var.bucket_prefix",
        "superseded_expiry_days": "var.superseded_expiry_days",
    },
    "catalog": {
        "source": '"./modules/catalog"',
        "lake_bucket": 'module.storage.bucket_names["lake"]',
    },
    "athena": {
        "source": '"./modules/athena"',
        "results_bucket": 'module.storage.bucket_names["athena-results"]',
        "kms_key_arn": "module.storage.kms_key_arn",
        "bytes_scanned_cutoff_per_query": "var.bytes_scanned_cutoff_per_query",
    },
    "iam": {
        "source": '"./modules/iam"',
        "landing_bucket": 'module.storage.bucket_names["landing"]',
        "lake_bucket": 'module.storage.bucket_names["lake"]',
        "results_bucket": 'module.storage.bucket_names["athena-results"]',
        "kms_key_arn": "module.storage.kms_key_arn",
        "function_names": "local.function_names",
        "glue_job_name": "local.glue_job_name",
        "state_machine_name": "local.state_machine_name",
        "workgroup_name": "module.athena.workgroup_name",
        "silver_tables": 'module.catalog.table_names["silver"]',
    },
    "compute": {
        "source": '"./modules/compute"',
        "function_names": "local.function_names",
        "role_arns": "module.iam.role_arns",
        "glue_job_name": "local.glue_job_name",
        "landing_bucket": 'module.storage.bucket_names["landing"]',
        "lake_bucket": 'module.storage.bucket_names["lake"]',
        "kms_key_arn": "module.storage.kms_key_arn",
        "state_machine_arn": "module.iam.state_machine_arn",
        "log_retention_days": "var.log_retention_days",
        "extra_py_files": "var.glue_extra_py_files",
    },
    "orchestration": {
        "source": '"./modules/orchestration"',
        "landing_bucket": 'module.storage.bucket_names["landing"]',
        "function_arns": "module.compute.function_arns",
        "role_arn": 'module.iam.role_arns["state_machine"]',
        "state_machine_name": "local.state_machine_name",
        "glue_job_name": "module.compute.glue_job_name",
        "workgroup_name": "module.athena.workgroup_name",
    },
}


@pytest.mark.parametrize("name", sorted(EXPECTED_WIRING))
def test_root_passes_each_value_to_the_right_module(name: str) -> None:
    assert module_arguments(name) == EXPECTED_WIRING[name]


def test_root_has_no_module_that_is_not_pinned() -> None:
    text = ROOT_MAIN.read_text(encoding="utf-8")
    assert sorted(re.findall(r'^module "(\w+)"', text, re.M)) == sorted(EXPECTED_WIRING)


COMPUTE = ROOT / "infra" / "modules" / "compute" / "main.tf"


def block_text(path: Path, header: str) -> str:
    text = path.read_text(encoding="utf-8")
    match = re.search(rf"^{re.escape(header)} \{{\n(.*?)^\}}", text, re.S | re.M)
    assert match
    return match.group(1)


def test_functions_wait_for_their_log_groups() -> None:
    body = block_text(COMPUTE, 'resource "aws_lambda_function" "this"')
    found = re.findall(r"^  depends_on\s+= (.+)$", body, re.M)
    assert found == ["[aws_cloudwatch_log_group.lambda]"]


def test_provider_tags_every_resource_with_the_project() -> None:
    body = block_text(ROOT_MAIN, 'provider "aws"')
    assert re.findall(r"^  region\s+= (.+)$", body, re.M) == ["var.region"]
    assert re.findall(r"^    tags\s+= (.+)$", body, re.M) == [
        'merge({ project = "ledgerpipe" }, var.tags)'
    ]


def test_function_timeouts_are_below_the_state_timeout() -> None:
    infra = ROOT / "infra"
    compute = (infra / "modules" / "compute" / "main.tf").read_text(encoding="utf-8")
    timeouts = [int(n) for n in re.findall(r"timeout = (\d+) \}", compute)]
    assert len(timeouts) == 5
    asl = (infra / "statemachine" / "ledgerpipe-run.asl.json.tftpl").read_text(
        encoding="utf-8"
    )
    invoke = r'"arn:aws:states:::lambda:invoke".*?"TimeoutSeconds": (\d+)'
    states = [int(n) for n in re.findall(invoke, asl, re.S)]
    assert len(states) == 6
    assert max(timeouts) < min(states)
