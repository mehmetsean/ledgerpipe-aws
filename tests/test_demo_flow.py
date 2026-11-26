import csv
import json
import os
import re
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest

from asl_helpers import real_definition
from conftest import exact
from demo_helpers import ROOT, flow, report
from ledgerpipe import cost, quality
from ledgerpipe.handlers import clients
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.planting import Counts
from ledgerpipe.schema import TABLES

PASS_PATH = [
    "QualityGate",
    "QualityChoice",
    "CopyToBronze",
    "Transform",
    "SwapSilver",
    "GoldQueries",
    "CreateViews",
    "CreateViews/CreateView",
    "CreateViews/ViewCreated",
    "ReportSucceeded",
    "Succeeded",
]
REJECT_PATH = ["QualityGate", "QualityChoice", "ReportRejected", "Rejected"]
TIED = ("ap_invoices", "ap_payments", "ar_invoices", "ar_receipts")
GOLD_NAMES = [
    "dim_account",
    "fct_gl_line",
    "fct_trial_balance_monthly",
    "rpt_income_statement_monthly",
    "rpt_balance_sheet_monthly",
    "rpt_ar_aging",
    "rpt_ap_aging",
]


def read_csv(folder):
    tables = {}
    for name in TABLES:
        with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            tables[name] = list(csv.DictReader(stream))
    return tables


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    folder = flow.generate(tmp_path_factory.mktemp("direct") / "batch")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    return read_csv(folder), sorted(manifest["files"])


@pytest.fixture(scope="module")
def accepted(tmp_path_factory):
    return flow.run_batch(False, tmp_path_factory.mktemp("accepted"))


@pytest.fixture(scope="module")
def rejected(tmp_path_factory):
    return flow.run_batch(True, tmp_path_factory.mktemp("rejected"))


def states(run):
    return [step.state for step in run.report.steps]


def failed(run):
    return {
        (c.name, c.table): (c.failed_rows, c.sample_ids)
        for c in run.report.checks
        if c.failed_rows > 0
    }


def calls(run):
    return dict(run.report.api_calls)


def step_seconds(run):
    return {s.state: Decimal(s.seconds) for s in run.report.steps if s.seconds}


def inner_success_path():
    defn = flow.definition()["States"]["CreateViews"]["ItemProcessor"]
    names = [defn["StartAt"]]
    while defn["States"][names[-1]]["Type"] != "Succeed":
        names.append(defn["States"][names[-1]]["Next"])
    return names


def test_accepted_run_reaches_the_success_state(accepted):
    made = accepted.report
    assert made.status == "succeeded"
    assert made.batch_id == "demo-accepted"
    assert made.landing_status == "started"
    assert re.fullmatch(r"batch-demo-accepted-[0-9a-f]{12}", made.execution_name)
    assert states(accepted) == PASS_PATH
    assert accepted.planted is None
    assert made.planted == ()
    assert made.error == ""


def test_accepted_row_counts_equal_a_direct_count(accepted, clean):
    tables, _ = clean
    assert [r.table for r in accepted.report.row_counts] == list(TABLES)
    for row in accepted.report.row_counts:
        direct = len(tables[row.table])
        assert direct > 0
        assert row.landing == str(direct)
        assert row.silver == str(direct)


def test_accepted_check_results_equal_a_direct_run(accepted, clean):
    tables, _ = clean
    direct = quality.run_checks(tables)
    made = accepted.report
    assert [
        (c.name, c.table, c.severity, c.failed_rows, c.sample_ids) for c in direct
    ] == [
        (c.name, c.table, c.severity, c.failed_rows, c.sample_ids) for c in made.checks
    ]
    warned = [c for c in direct if c.failed_rows > 0 and c.severity == "warn"]
    assert len(direct) > 0
    assert made.checks_run == len(direct)
    assert made.blocking == 0
    assert made.warnings == len(warned) == 1
    assert list(failed(accepted)) == [("duplicate_payment", "ap_payments")]


def test_accepted_cost_equals_a_direct_estimate(accepted):
    made = accepted.report
    direct = cost.as_dict(cost.estimate(accepted.usage, cost.load_prices()))
    assert direct["label"] == made.cost_label
    assert made.run_total == direct["run_total"]
    assert Decimal(made.run_total) > 0
    assert [report.CostLine(**item) for item in direct["items"]] == list(
        made.cost_lines
    )
    assert [report.CostLine(**item) for item in direct["fixed_monthly"]] == list(
        made.fixed_lines
    )
    assert [line.name for line in made.fixed_lines] == ["kms_key"]


def test_accepted_usage_counts_are_the_hand_counts(accepted, clean):
    _, files = clean
    usage = accepted.usage
    seconds = {step.state: step.seconds for step in accepted.report.steps}
    tables = len(TABLES)
    assert tables == 10
    assert len(files) == 14
    assert flow.MONTHS == 3
    assert usage.lambda_requests == 5
    assert inner_success_path() == ["CreateView", "ViewCreated"]
    outer = [state for state in PASS_PATH if "/" not in state]
    assert len(outer) == 9
    assert usage.sfn_transitions == len(outer) + 2 * len(GOLD_NAMES) == 23
    assert usage.athena_bytes == ()
    assert usage.glue_dpu_seconds == Decimal(seconds["Transform"]) * Decimal("0.0625")
    assert usage.glue_dpu_seconds > 0
    assert usage.lambda_gb_seconds > 0
    assert calls(accepted) == {
        "PutObject": len(files) + 1 + 1 + (tables - 1) + flow.MONTHS,
        "CopyObject": tables,
        "GetObject": 1 + tables + tables,
        "HeadObject": len(files) + tables,
        "ListObjectsV2": 1 + tables,
    }
    assert usage.s3_gets == 21 + 24
    assert usage.s3_puts == 28 + 10 + 11


def test_accepted_usage_amounts_come_from_seconds(accepted):
    seconds = step_seconds(accepted)
    landing = Decimal(accepted.landing_seconds)
    assert landing > 0
    assert seconds["ReportSucceeded"] > 0
    assert accepted.usage.lambda_gb_seconds == (
        landing * 256
        + seconds["QualityGate"] * 512
        + seconds["CopyToBronze"] * 256
        + seconds["SwapSilver"] * 256
    ) / Decimal(1024)


def test_round_usage_amounts_print_the_same_in_a_direct_estimate():
    run = flow.Run.__new__(flow.Run)
    run.defn = real_definition()
    run.outcomes = {}
    run.landing_seconds = 0.4
    run.seconds = {"Transform": 160.0}
    run.aws = SimpleNamespace(calls=Counter())
    usage = run.measure()
    assert str(usage.lambda_gb_seconds) == "0.1"
    assert str(usage.glue_dpu_seconds) == "10"


def test_view_creation_is_ddl_and_is_not_billed(accepted):
    lines = {line.name: line for line in accepted.report.cost_lines}
    assert (lines["athena_bytes"].quantity, lines["athena_bytes"].cost) == (
        "0",
        "0.0000000000",
    )
    note = " ".join(accepted.report.usage_notes)
    assert "CREATE VIEW is DDL" in note
    url = "https://aws.amazon.com/athena/pricing/"
    for text in (note, (ROOT / "docs" / "cost.md").read_text(encoding="utf-8")):
        assert url in text
        assert "read 2026-11-25" in text


def test_rejected_usage_amounts_come_from_seconds(rejected):
    seconds = step_seconds(rejected)
    landing = Decimal(rejected.landing_seconds)
    assert landing > 0
    assert rejected.usage.lambda_gb_seconds == (
        landing * 256 + seconds["QualityGate"] * 512
    ) / Decimal(1024)


def test_memory_sizes_match_the_terraform():
    text = (ROOT / "infra/modules/compute/main.tf").read_text(encoding="utf-8")
    found = {
        name: int(size)
        for name, size in re.findall(r"(\w+)\s*= \{ memory = (\d+),", text)
    }
    assert len(found) == 5
    assert found == flow.MEMORY_MB
    assert set(flow.LAMBDA_STATES.values()) | {"on_landing"} == set(found)
    capacity = re.search(r"max_capacity\s*=\s*([0-9.]+)", text)
    assert capacity and Decimal(capacity.group(1)) == flow.GLUE_DPU


def test_usage_notes_name_the_dpu_share():
    notes = " ".join(flow.USAGE_NOTES)
    assert f"times {flow.GLUE_DPU} DPU" in notes
    assert f"minimum seconds in prices.toml times {flow.GLUE_DPU} DPU" in notes
    assert "The minimum applies only when the Glue seconds are above zero" in notes
    assert "With zero Glue seconds it is zero." in notes


def test_accepted_glue_line_bills_the_minimum_at_the_job_capacity(accepted):
    assert accepted.usage.glue_capacity_dpu == Decimal("0.0625")
    assert step_seconds(accepted)["Transform"] < 60
    lines = {line.name: line for line in accepted.report.cost_lines}
    assert lines["glue_dpu_seconds"].quantity == "3.75"
    assert lines["glue_dpu_seconds"].cost == "0.0004583333"


def test_rejected_glue_line_is_zero_with_no_minimum(rejected):
    assert "Transform" not in step_seconds(rejected)
    assert rejected.usage.glue_dpu_seconds == 0
    lines = {line.name: line for line in rejected.report.cost_lines}
    glue = lines["glue_dpu_seconds"]
    assert (glue.quantity, glue.cost) == ("0", "0.0000000000")
    text = report.render(rejected.report)
    assert "The minimum applies only when the Glue seconds are above zero" in text


def test_accepted_gold_previews(accepted, clean):
    tables, _ = clean
    views = accepted.report.previews
    assert [view.name for view in views] == GOLD_NAMES
    assert len(flow.gold_files()) == len(GOLD_NAMES)
    totals = {view.name: view.total for view in views}
    assert totals["dim_account"] == len(tables["chart_of_accounts"])
    assert totals["fct_gl_line"] == len(tables["journal_lines"])
    assert totals["rpt_income_statement_monthly"] == flow.MONTHS
    for view in views:
        assert 0 < len(view.rows) == min(view.total, flow.PREVIEW_ROWS)
        assert all(len(row) == len(view.columns) for row in view.rows)
    first = views[0]
    accounts = sorted(tables["chart_of_accounts"], key=lambda r: r["account_id"])
    assert first.columns[0] == "account_id"
    assert [row[0] for row in first.rows] == [
        r["account_id"] for r in accounts[: flow.PREVIEW_ROWS]
    ]


def test_accepted_timings(accepted):
    for step in accepted.report.steps:
        if step.state in flow.RAN:
            assert step.ran == flow.RAN[step.state]
            assert float(step.seconds) >= 0
        else:
            assert (step.ran, step.seconds) == ("no task", "")
    assert float(accepted.report.seconds) > 0
    assert accepted.report.started_at < accepted.report.finished_at


def test_every_task_state_of_the_file_has_a_stand_in():
    defn = flow.definition()
    tasks = {n for n, s in defn["States"].items() if s["Type"] == "Task"}
    inner = defn["States"]["CreateViews"]["ItemProcessor"]["States"]
    tasks |= {f"CreateViews/{n}" for n, s in inner.items() if s["Type"] == "Task"}
    assert tasks == set(flow.RAN)
    assert set(flow.LAMBDA_STATES) | {"Transform", flow.VIEW_STATE} == tasks


def test_rejected_run_takes_the_rejected_path(rejected):
    made = rejected.report
    assert made.status == "rejected"
    assert made.batch_id == "demo-rejected"
    assert states(rejected) == REJECT_PATH
    assert made.previews == ()
    assert [r.silver for r in made.row_counts] == ["not loaded"] * len(TABLES)
    assert rejected.usage.athena_bytes == ()
    assert rejected.usage.glue_dpu_seconds == 0
    assert rejected.usage.lambda_requests == 3
    assert rejected.usage.sfn_transitions == 4


def test_rejected_report_has_exactly_the_planted_counts(rejected, clean):
    tables, _ = clean
    planted = rejected.planted
    assert flow.PLANTED == Counts(1, 1, 1, 1, 1)
    for ids in (
        planted.unbalanced,
        planted.orphan_fk,
        planted.duplicate_pk,
        planted.bad_period,
        planted.negative_cents,
    ):
        assert len(ids) == 1
    tied = {("ap_invoices", planted.negative_cents[0])}
    for name in TIED:
        key = TABLES[name].primary_key[0]
        tied |= {
            (name, row[key])
            for row in tables[name]
            if row["je_id"] in planted.unbalanced
        }
    by_table = {}
    for name, row_id in sorted(tied):
        by_table.setdefault(name, []).append(row_id)
    expected = {
        ("entry_balanced", "journal_lines"): (1, planted.unbalanced),
        ("foreign_key_resolves", "journal_lines"): (1, planted.orphan_fk),
        ("primary_key_unique", "customers"): (1, planted.duplicate_pk),
        ("period_format", "journal_lines"): (1, planted.bad_period),
        ("amount_not_negative", "ap_invoices"): (1, planted.negative_cents),
        ("duplicate_payment", "ap_payments"): (1, ("APP-000020",)),
    }
    for name, ids in by_table.items():
        expected[("subledger_ties_to_entry", name)] = (len(ids), tuple(ids))
    assert failed(rejected) == expected
    assert rejected.report.blocking == 5 + len(by_table)
    assert rejected.report.warnings == 1
    assert rejected.report.planted == (
        ("unbalanced entry", planted.unbalanced[0]),
        ("orphan foreign key", planted.orphan_fk[0]),
        ("duplicate primary key", planted.duplicate_pk[0]),
        ("bad period", planted.bad_period[0]),
        ("negative amount", planted.negative_cents[0]),
    )


def test_rejected_landing_rows_show_the_duplicated_customer(rejected, clean):
    tables, _ = clean
    rows = {r.table: r.landing for r in rejected.report.row_counts}
    assert rows["customers"] == str(len(tables["customers"]) + 1)
    assert rows["journal_lines"] == str(len(tables["journal_lines"]))


def failed_table_rows(text):
    start = text.index("<caption>Checks with failed rows</caption>")
    body = text[start : text.index("</tbody>", start)]
    return re.findall(r"<tr>(.*?)</tr>", body.split("<tbody>", 1)[1])


def test_rejected_page_shows_the_planted_ids(rejected):
    text = report.render(rejected.report)
    assert '<span class="badge fail">rejected</span>' in text
    for _, ids in rejected.report.planted:
        assert f'<td class="txt">{ids}</td>' in text
    rows = failed_table_rows(text)
    assert len(rows) == len(failed(rejected)) > 5
    planted = rejected.planted.bad_period[0]
    assert (
        '<td class="txt">period_format</td><td class="txt">journal_lines</td>'
        '<td class="txt">error</td><td class="num">1</td>'
        f'<td class="txt">{planted}</td>'
    ) in rows
    assert "No gold view was built" in text


def test_accepted_page_shows_the_numbers(accepted):
    text = report.render(accepted.report)
    assert '<span class="badge pass">succeeded</span>' in text
    assert f'<td class="num">{accepted.report.run_total}</td>' in text
    for row in accepted.report.row_counts:
        cells = f'<td class="num">{row.landing}</td><td class="num">{row.silver}</td>'
        assert f'<td class="txt">{row.table}</td>{cells}' in text


def test_run_leaves_no_environment_or_client_behind(accepted):
    for name in flow.ENV_NAMES:
        assert name not in os.environ
    assert clients.OVERRIDES == {}


def test_local_aws_ignores_and_restores_outside_aws_settings(monkeypatch):
    outside = {
        "AWS_ENDPOINT_URL": "http://127.0.0.1:9",
        "AWS_ENDPOINT_URL_S3": "http://127.0.0.1:9",
        "AWS_PROFILE": "ledgerpipe-missing-profile",
        "AWS_ACCESS_KEY_ID": "outside-key",
    }
    for name, value in outside.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AWS_CONFIG_FILE", raising=False)
    monkeypatch.delenv("AWS_SHARED_CREDENTIALS_FILE", raising=False)
    with flow.local_aws() as aws:
        assert "AWS_PROFILE" not in os.environ
        assert "AWS_ENDPOINT_URL_S3" not in os.environ
        assert os.environ["AWS_CONFIG_FILE"] == os.devnull
        aws.s3.put_object(Bucket=flow.LANDING, Key="one", Body=b"abc")
        body = aws.reader.get_object(Bucket=flow.LANDING, Key="one")["Body"]
        assert body.read() == b"abc"
    for name, value in outside.items():
        assert os.environ[name] == value
    assert "AWS_CONFIG_FILE" not in os.environ
    assert "AWS_SHARED_CREDENTIALS_FILE" not in os.environ


def test_failed_transform_takes_the_failure_path(tmp_path, monkeypatch):
    monkeypatch.setattr(flow.glue_job, "main", lambda argv: 1)
    run = flow.run_batch(False, tmp_path)
    assert run.report.status == "failed"
    assert states(run) == [
        "QualityGate",
        "QualityChoice",
        "CopyToBronze",
        "Transform",
        "ReportFailed",
        "RunFailed",
    ]
    assert run.report.previews == ()
    assert run.report.checks_run == len(run.report.checks) > 0
    assert run.usage.athena_bytes == ()
    assert run.usage.lambda_requests == 4


def test_failed_quality_gate_reports_without_counts(tmp_path, monkeypatch):
    def broken(event):
        raise HandlerError("stopped on purpose")

    monkeypatch.setattr(flow.steps, "run_quality_gate", broken)
    monkeypatch.setenv("LAKE_BUCKET", "kept-value")
    run = flow.run_batch(False, tmp_path)
    assert run.report.status == "failed"
    assert states(run) == ["QualityGate", "ReportFailed", "RunFailed"]
    assert run.report.checks == ()
    assert (run.report.checks_run, run.report.blocking, run.report.warnings) == (
        0,
        0,
        0,
    )
    assert os.environ["LAKE_BUCKET"] == "kept-value"
    assert "LANDING_BUCKET" not in os.environ


def test_incomplete_landing_stops_the_run(tmp_path, monkeypatch):
    real = flow.upload

    def short(s3, batch_id, folder):
        real(s3, batch_id, folder)
        s3.delete_object(Bucket=flow.LANDING, Key=f"batches/{batch_id}/vendors.csv")

    monkeypatch.setattr(flow, "upload", short)
    with pytest.raises(
        flow.TaskFailed, match=exact("the landing check ended as incomplete")
    ):
        flow.run_batch(False, tmp_path)
    assert clients.OVERRIDES == {}


def test_generator_failure_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(flow, "synthbiz_main", lambda args: 2)
    with pytest.raises(flow.TaskFailed, match=exact("synthbiz ended with exit code 2")):
        flow.generate(tmp_path / "batch")


def test_quoted_path_doubles_a_quote(tmp_path):
    assert flow._quoted(tmp_path / "it's") == "'" + str(tmp_path) + "/it''s'"


def test_docs_name_the_demo_constants_and_targets():
    spec = (ROOT / "docs" / "spec.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert f"`planting.plant` (seed {flow.PLANT_SEED}:" in spec
    assert f"a small seed {flow.SEED} batch" in spec
    assert flow.SIZE == "small"
    targets = set(re.findall(r"`make ([a-z0-9-]+)", readme + spec))
    assert {"demo", "demo-rejected"} <= targets
    for target in targets:
        assert f"\n{target}:" in makefile
    for name in ("report.html", "report-rejected.html"):
        assert f"--out demo/out/{name}" in makefile
        assert f"`demo/out/{name}`" in readme
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "demo/out/" in ignored


def test_design_doc_names_the_run_report_limits():
    from ledgerpipe.handlers import run_report

    design = (ROOT / "docs" / "design.md").read_text(encoding="utf-8")
    assert f"at most {run_report.MAX_CHECKS} items" in design
    assert f"text of at most {run_report.MAX_TEXT} characters" in design
    assert f"at most {run_report.MAX_SAMPLES} sample ids" in design
