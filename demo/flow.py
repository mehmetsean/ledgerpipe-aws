import contextlib
import csv
import functools
import hashlib
import io
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
import duckdb
from moto import mock_aws
from synthbiz.cli import main as synthbiz_main

from catalog import LocalCatalog
from ledgerpipe import cost, glue_job, steps
from ledgerpipe.asl import load_definition, walk
from ledgerpipe.handlers import clients, copy_to_bronze, on_landing, swap_silver
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.landing import read_table
from ledgerpipe.planting import Counts, Planted, plant
from ledgerpipe.schema import TABLES, columns
from ledgerpipe.steps import StepError
from report import Check, CostLine, Preview, Report, RowCount, Step

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "infra" / "statemachine" / "ledgerpipe-run.asl.json.tftpl"
GOLD = ROOT / "sql" / "gold"
REGION = "us-east-1"
LANDING = "ledgerpipe-demo-landing"
LAKE = "ledgerpipe-demo-lake"
SEED = 42
MONTHS = 3
SIZE = "small"
PLANT_SEED = 7
PLANTED = Counts(1, 1, 1, 1, 1)
PREVIEW_ROWS = 5
PARTITIONED = "journal_lines"
GLUE_DPU = Decimal("0.0625")
MEMORY_MB = {
    "on_landing": 256,
    "quality_gate": 512,
    "copy_to_bronze": 256,
    "swap_silver": 256,
    "run_report": 256,
}
LAMBDA_STATES = {
    "QualityGate": "quality_gate",
    "CopyToBronze": "copy_to_bronze",
    "SwapSilver": "swap_silver",
    "ReportSucceeded": "run_report",
    "ReportRejected": "run_report",
    "ReportFailed": "run_report",
}
REPORT_STATES = {
    "ReportSucceeded": "succeeded",
    "ReportRejected": "rejected",
    "ReportFailed": "failed",
}
VIEW_STATE = "CreateViews/CreateView"
GET_CLASS = ("GetObject", "HeadObject")
DEFINITION = json.dumps({"StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}})
ENV_NAMES = ("LANDING_BUCKET", "LAKE_BUCKET", "STATE_MACHINE_ARN")
FAKE_AWS_ENV = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_DEFAULT_REGION": REGION,
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_IGNORE_CONFIGURED_ENDPOINT_URLS": "true",
}


class TaskFailed(Exception):
    pass


@dataclass(frozen=True)
class LocalRun:
    report: Report
    usage: cost.RunUsage
    planted: Planted | None
    landing_seconds: str


@dataclass
class Aws:
    s3: Any
    reader: Any
    catalog: LocalCatalog
    calls: Counter[str]


def gold_files() -> list[Path]:
    return sorted(GOLD.glob("*.sql"))


def definition() -> dict[str, Any]:
    queries = [
        {"name": path.stem, "sql": path.read_text(encoding="utf-8")}
        for path in gold_files()
    ]
    subs = {
        f"{name}_arn": f"arn:aws:lambda:{REGION}:000000000000:function:{name}"
        for name in ("quality_gate", "copy_to_bronze", "swap_silver", "run_report")
    }
    subs["glue_job_name"] = "ledgerpipe-transform"
    subs["athena_workgroup"] = "ledgerpipe"
    return load_definition(TEMPLATE, subs, {"gold_queries": json.dumps(queries)})


def generate(out: Path) -> Path:
    args = ["generate", "--seed", str(SEED), "--months", str(MONTHS)]
    args += ["--size", SIZE, "--format", "csv", "--out", str(out)]
    with contextlib.redirect_stdout(io.StringIO()):
        code = synthbiz_main(args)
    if code != 0:
        raise TaskFailed(f"synthbiz ended with exit code {code}")
    return out


def read_tables(folder: Path) -> dict[str, list[dict[str, str]]]:
    tables = {}
    for name in TABLES:
        path = folder / f"{name}.csv"
        with path.open("r", encoding="utf-8", newline="") as stream:
            tables[name] = list(read_table(stream, name))
    return tables


def plant_errors(folder: Path) -> Planted:
    changed, planted = plant(read_tables(folder), PLANT_SEED, PLANTED)
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, rows in changed.items():
        path = folder / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(columns(name))
            for row in rows:
                writer.writerow([row[column] for column in columns(name)])
        manifest["files"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return planted


@contextlib.contextmanager
def fake_aws_env() -> Iterator[None]:
    names = [n for n in os.environ if n.startswith("AWS_")]
    kept = {name: os.environ.get(name) for name in [*names, *FAKE_AWS_ENV]}
    try:
        for name in names:
            del os.environ[name]
        os.environ.update(FAKE_AWS_ENV)
        yield
    finally:
        for name, value in kept.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@contextlib.contextmanager
def local_aws() -> Iterator[Aws]:
    kept = {name: os.environ.get(name) for name in ENV_NAMES}
    overrides = dict(clients.OVERRIDES)
    try:
        with fake_aws_env(), mock_aws():
            s3 = boto3.client("s3", region_name=REGION)
            sfn = boto3.client("stepfunctions", region_name=REGION)
            s3.create_bucket(Bucket=LANDING)
            s3.create_bucket(Bucket=LAKE)
            made = sfn.create_state_machine(
                name="ledgerpipe-run",
                definition=DEFINITION,
                roleArn="arn:aws:iam::000000000000:role/local",
            )
            os.environ["LANDING_BUCKET"] = LANDING
            os.environ["LAKE_BUCKET"] = LAKE
            os.environ["STATE_MACHINE_ARN"] = made["stateMachineArn"]
            calls: Counter[str] = Counter()

            def count(model: Any, **_: Any) -> None:
                calls[model.name] += 1

            s3.meta.events.register("before-call.s3", count)
            catalog = LocalCatalog(LAKE)
            clients.OVERRIDES.update(s3=s3, stepfunctions=sfn, glue=catalog)
            yield Aws(s3, boto3.client("s3", region_name=REGION), catalog, calls)
    finally:
        clients.OVERRIDES.clear()
        clients.OVERRIDES.update(overrides)
        for name, value in kept.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def upload(s3: Any, batch_id: str, folder: Path) -> None:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name in [*sorted(manifest["files"]), "manifest.json"]:
        s3.put_object(
            Bucket=LANDING,
            Key=f"batches/{batch_id}/{name}",
            Body=(folder / name).read_bytes(),
            ChecksumAlgorithm="SHA256",
        )


def read_json(aws: Aws, key: str) -> dict[str, Any]:
    body = aws.reader.get_object(Bucket=LAKE, Key=key)["Body"].read()
    found: dict[str, Any] = json.loads(body)
    return found


def _download(aws: Aws, location: str, target: Path) -> None:
    prefix = location[len(f"s3://{LAKE}/") :]
    pages = aws.reader.get_paginator("list_objects_v2").paginate(
        Bucket=LAKE, Prefix=prefix
    )
    for page in pages:
        for item in page.get("Contents", []):
            path = target / item["Key"][len(prefix) :]
            path.parent.mkdir(parents=True, exist_ok=True)
            aws.reader.download_file(LAKE, item["Key"], str(path))


def _quoted(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def open_gold(aws: Aws, work: Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        config={
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    )
    con.execute("CREATE SCHEMA ledger_silver")
    con.execute("CREATE SCHEMA ledger_gold")
    for name in TABLES:
        folder = work / "silver" / name
        if name == PARTITIONED:
            for period, location in aws.catalog.partition_locations().items():
                _download(aws, location, folder / f"period={period}")
            files = _quoted(folder / "*" / "*.parquet")
            source = (
                f"read_parquet({files}, hive_partitioning = true, "
                "hive_types = {'period': 'VARCHAR'})"
            )
        else:
            _download(aws, aws.catalog.location(name), folder)
            source = f"read_parquet({_quoted(folder / '*.parquet')})"
        con.execute(f"CREATE VIEW ledger_silver.{name} AS SELECT * FROM {source}")
    for path in gold_files():
        con.execute(path.read_text(encoding="utf-8"))
    return con


def _count(con: duckdb.DuckDBPyConnection, name: str) -> int:
    row = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()
    return int(row[0]) if row else 0


def previews(con: duckdb.DuckDBPyConnection) -> tuple[Preview, ...]:
    found = []
    for path in gold_files():
        view = path.stem.split("_", 1)[1]
        cursor = con.execute(
            f"SELECT * FROM ledger_gold.{view} ORDER BY ALL LIMIT {PREVIEW_ROWS}"
        )
        head = tuple(str(item[0]) for item in cursor.description)
        rows = tuple(
            tuple("" if value is None else str(value) for value in row)
            for row in cursor.fetchall()
        )
        found.append(Preview(view, head, rows, _count(con, f"ledger_gold.{view}")))
    return tuple(found)


def _seconds(value: float) -> str:
    return f"{value:.3f}"


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _quantity(value: Decimal) -> Decimal:
    return Decimal(_plain(value))


class Run:
    def __init__(self, aws: Aws, work: Path, batch_id: str) -> None:
        self.aws = aws
        self.work = work
        self.batch_id = batch_id
        self.event = {
            "batch_id": batch_id,
            "landing_bucket": LANDING,
            "report_bucket": LAKE,
        }
        self.defn = definition()
        self.started = datetime.now(timezone.utc)
        self.outcomes: dict[str, str] = {}
        self.seconds: dict[str, float] = {}
        self.landing_seconds = 0.0
        self.quality: dict[str, Any] | None = None
        self.con: duckdb.DuckDBPyConnection | None = None
        self.calls: dict[str, int] = {}
        self.usage = cost.RunUsage(Decimal(0), 0, 0, Decimal(0), GLUE_DPU, [], 0, 0)
        self.tasks: dict[str, Callable[[], None]] = {
            "QualityGate": self.quality_gate,
            "CopyToBronze": self.copy_to_bronze,
            "Transform": self.transform,
            "SwapSilver": self.swap_silver,
            VIEW_STATE: self.create_views,
        }
        for state in REPORT_STATES:
            self.tasks[state] = functools.partial(self.report, state)

    def quality_gate(self) -> None:
        self.quality = dict(steps.run_quality_gate(self.event))
        if self.quality["passed"]:
            self.outcomes["QualityChoice"] = "CopyToBronze"

    def copy_to_bronze(self) -> None:
        copy_to_bronze.handler(self.event, None)

    def transform(self) -> None:
        args = ["--batch_id", self.batch_id, "--landing_bucket", LANDING]
        code = glue_job.main([*args, "--report_bucket", LAKE])
        if code != 0:
            raise TaskFailed(f"the transform ended with exit code {code}")

    def swap_silver(self) -> None:
        swap_silver.handler(self.event, None)

    def create_views(self) -> None:
        self.con = open_gold(self.aws, self.work)

    def measure(self) -> cost.RunUsage:
        path = walk(self.defn, self.outcomes)
        gb_seconds = Decimal(_seconds(self.landing_seconds)) * MEMORY_MB["on_landing"]
        for state, name in LAMBDA_STATES.items():
            took = Decimal(_seconds(self.seconds.get(state, 0.0)))
            gb_seconds += took * MEMORY_MB[name]
        queries = len(gold_files()) if VIEW_STATE in self.seconds else 0
        inner = sum(1 for state in path if "/" in state)
        self.calls = dict(self.aws.calls)
        calls = self.aws.calls
        gets = sum(calls[name] for name in GET_CLASS)
        return cost.RunUsage(
            lambda_gb_seconds=_quantity(gb_seconds / 1024),
            lambda_requests=1 + sum(1 for state in path if state in LAMBDA_STATES),
            sfn_transitions=len(path) - inner + inner * queries,
            glue_dpu_seconds=_quantity(
                Decimal(_seconds(self.seconds.get("Transform", 0.0))) * GLUE_DPU
            ),
            glue_capacity_dpu=GLUE_DPU,
            athena_bytes=[],
            s3_puts=sum(calls.values()) - gets,
            s3_gets=gets,
        )

    def report(self, state: str) -> None:
        self.usage = self.measure()
        usage = self.usage
        checks = None
        counts = None
        if self.quality is not None:
            counts = self.quality["counts"]
            checks = read_json(self.aws, self.quality["report_key"])["results"]
        steps.run_report_handler(
            {
                "batch_id": self.batch_id,
                "status": REPORT_STATES[state],
                "report_bucket": LAKE,
                "started_at": self.started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "counts": counts,
                "checks": checks,
                "usage": {
                    "lambda_gb_seconds": _plain(usage.lambda_gb_seconds),
                    "lambda_requests": usage.lambda_requests,
                    "sfn_transitions": usage.sfn_transitions,
                    "glue_dpu_seconds": _plain(usage.glue_dpu_seconds),
                    "glue_capacity_dpu": _plain(usage.glue_capacity_dpu),
                    "athena_bytes": list(usage.athena_bytes),
                    "s3_puts": usage.s3_puts,
                    "s3_gets": usage.s3_gets,
                },
            }
        )

    def step(self, state: str) -> None:
        clock = time.perf_counter()
        try:
            self.tasks[state]()
            self.outcomes[state] = "ok"
        except (HandlerError, StepError, TaskFailed):
            self.outcomes[state] = "fail"
        self.seconds[state] = time.perf_counter() - clock

    def drive(self) -> list[str]:
        while True:
            path = walk(self.defn, self.outcomes)
            waiting = [s for s in path if s in self.tasks and s not in self.seconds]
            if not waiting:
                return path
            self.step(waiting[0])


RAN = {
    "QualityGate": "quality_gate.handler with moto S3",
    "CopyToBronze": "copy_to_bronze.handler with moto S3",
    "Transform": "glue_job.main with moto S3",
    "SwapSilver": "swap_silver.handler with an in-memory catalog",
    VIEW_STATE: "every sql/gold file in DuckDB, in name order",
    "ReportSucceeded": "run_report.handler with moto S3",
    "ReportRejected": "run_report.handler with moto S3",
    "ReportFailed": "run_report.handler with moto S3",
}


def _steps(run: Run, path: list[str]) -> tuple[Step, ...]:
    found = []
    for state in path:
        if state in run.seconds:
            found.append(Step(state, RAN[state], _seconds(run.seconds[state])))
        else:
            found.append(Step(state, "no task", ""))
    return tuple(found)


def _row_counts(run: Run, landing: dict[str, int]) -> tuple[RowCount, ...]:
    found = []
    for name in TABLES:
        silver = "not loaded"
        if run.con is not None:
            silver = str(_count(run.con, f"ledger_silver.{name}"))
        found.append(RowCount(name, str(landing[name]), silver))
    return tuple(found)


def _lines(items: list[dict[str, str]]) -> tuple[CostLine, ...]:
    return tuple(
        CostLine(item["name"], item["quantity"], item["unit"], item["cost"])
        for item in items
    )


def _planted(planted: Planted | None) -> tuple[tuple[str, str], ...]:
    if planted is None:
        return ()
    return (
        ("unbalanced entry", ", ".join(planted.unbalanced)),
        ("orphan foreign key", ", ".join(planted.orphan_fk)),
        ("duplicate primary key", ", ".join(planted.duplicate_pk)),
        ("bad period", ", ".join(planted.bad_period)),
        ("negative amount", ", ".join(planted.negative_cents)),
    )


USAGE_NOTES = (
    "Lambda GB-seconds: the local seconds of each handler call times the memory "
    "size set for that function in the Terraform. The report step is counted as "
    "a request, but its own seconds are not known when it writes the estimate.",
    "Step Functions transitions: one per state outside the Map in the walked "
    "path, and for each gold file one per state that its Map item passes.",
    "Glue DPU-seconds: the local seconds of the transform times 0.0625 DPU. "
    "The cost table shows the billed quantity. The minimum applies only when "
    "the Glue seconds are above zero: the bill is then at least the minimum "
    "seconds in prices.toml times 0.0625 DPU. With zero Glue seconds it is "
    "zero.",
    "Athena bytes: zero. The run only creates views, CREATE VIEW is DDL, and "
    "Athena does not charge for DDL statements "
    "(https://aws.amazon.com/athena/pricing/, read 2026-11-25). Queries that "
    "read the views later are not part of this run.",
    "S3 requests: the calls the handlers, the transform and the batch upload "
    "made to moto S3 before the report step. GetObject and HeadObject are the "
    "GET class, every other call is the PUT class.",
    "None of these numbers was measured on AWS.",
)


def build(
    run: Run,
    path: list[str],
    landed: on_landing.LandingResult,
    landing_rows: dict[str, int],
    planted: Planted | None,
) -> Report:
    saved = read_json(run.aws, f"runs/{run.batch_id}/report.json")
    counts = saved["counts"] or {"checks": 0, "blocking": 0, "warnings": 0}
    error = "" if run.quality is None else str(run.quality["error"])
    return Report(
        batch_id=run.batch_id,
        status=saved["status"],
        landing_status=landed["status"],
        execution_name=landed["execution_name"],
        started_at=saved["started_at"],
        finished_at=saved["finished_at"],
        seconds=_seconds(saved["seconds"]),
        checks_run=counts["checks"],
        blocking=counts["blocking"],
        warnings=counts["warnings"],
        error=error,
        planted=_planted(planted),
        checks=tuple(
            Check(
                item["name"],
                item["table"],
                item["severity"],
                item["failed_rows"],
                tuple(item["sample_ids"]),
            )
            for item in saved["checks"] or []
        ),
        steps=_steps(run, path),
        row_counts=_row_counts(run, landing_rows),
        previews=() if run.con is None else previews(run.con),
        cost_label=saved["cost"]["label"],
        cost_lines=_lines(saved["cost"]["items"]),
        fixed_lines=_lines(saved["cost"]["fixed_monthly"]),
        run_total=saved["cost"]["run_total"],
        usage_notes=USAGE_NOTES,
        api_calls=tuple(sorted(run.calls.items())),
    )


def run_batch(rejected: bool, work: Path) -> LocalRun:
    batch_id = "demo-rejected" if rejected else "demo-accepted"
    folder = generate(work / "batch")
    planted = plant_errors(folder) if rejected else None
    landing_rows = {name: len(rows) for name, rows in read_tables(folder).items()}
    with local_aws() as aws:
        upload(aws.s3, batch_id, folder)
        run = Run(aws, work, batch_id)
        clock = time.perf_counter()
        landed = on_landing.handler(
            {
                "detail-type": "Object Created",
                "detail": {
                    "bucket": {"name": LANDING},
                    "object": {"key": f"batches/{batch_id}/manifest.json"},
                },
            },
            None,
        )
        run.landing_seconds = time.perf_counter() - clock
        if landed["status"] != "started":
            raise TaskFailed(f"the landing check ended as {landed['status']}")
        try:
            path = run.drive()
            report = build(run, path, landed, landing_rows, planted)
        finally:
            if run.con is not None:
                run.con.close()
    return LocalRun(report, run.usage, planted, _seconds(run.landing_seconds))
