import csv
import io
import runpy
import sys
from unittest import mock

import pyarrow.parquet as pq
import pytest
from botocore.exceptions import ClientError
from synthbiz.cli import main as generate

from conftest import LAKE, LANDING
from ledgerpipe.glue_job import main
from ledgerpipe.schema import TABLES
from ledgerpipe.steps import bronze_key, silver_prefix
from ledgerpipe.transform import TransformError

BATCH = "seed-1-small"


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    out = tmp_path_factory.mktemp("glue") / "batch"
    args = ["generate", "--seed", "1", "--months", "2", "--size", "small"]
    assert generate([*args, "--format", "csv", "--out", str(out)]) == 0
    return {t: (out / f"{t}.csv").read_bytes() for t in TABLES}


def argv(batch_id=BATCH, *extra):
    return [
        "--batch_id",
        batch_id,
        "--landing_bucket",
        LANDING,
        "--report_bucket",
        LAKE,
        *extra,
    ]


def put_bronze(aws, files, batch_id=BATCH, changes=None):
    data = {**files, **(changes or {})}
    for table, body in data.items():
        key = bronze_key(table, batch_id)
        aws.s3.put_object(Bucket=LAKE, Key=key, Body=body)


def read_back(aws, key):
    body = aws.s3.get_object(Bucket=LAKE, Key=key)["Body"].read()
    return pq.read_table(io.BytesIO(body))


def csv_rows(data):
    return len(data.decode("utf-8").splitlines()) - 1


def test_every_table_is_written_under_its_silver_prefix(aws, files):
    put_bronze(aws, files)
    assert main(argv()) == 0
    for table in TABLES:
        prefix = silver_prefix(table, BATCH)
        found = aws.keys(LAKE, prefix)
        assert found
        assert all(key.endswith(".parquet") for key in found)
        total = sum(read_back(aws, key).num_rows for key in found)
        assert total == csv_rows(files[table])


def test_journal_lines_are_split_by_period(aws, files):
    put_bronze(aws, files)
    main(argv())
    prefix = silver_prefix("journal_lines", BATCH)
    found = aws.keys(LAKE, prefix)
    assert len(found) >= 2
    for key in found:
        folder = key[len(prefix) :].split("/")[0]
        assert folder.startswith("period=")
        assert "period" not in read_back(aws, key).column_names
    plain = aws.keys(LAKE, silver_prefix("vendors", BATCH))
    assert plain == [f"{silver_prefix('vendors', BATCH)}part-0.parquet"]


def test_extra_job_arguments_are_ignored(aws, files):
    put_bronze(aws, files)
    assert main(argv(BATCH, "--JOB_NAME", "ledgerpipe-transform")) == 0


def test_rerun_gives_the_same_keys(aws, files):
    put_bronze(aws, files)
    main(argv())
    first = aws.keys(LAKE, "silver/")
    assert main(argv()) == 0
    assert aws.keys(LAKE, "silver/") == first


def test_bad_table_uploads_nothing(aws, files, capsys):
    put_bronze(aws, files, changes={"vendors": b"wrong,header\n1,2\n"})
    assert main(argv()) == 1
    assert aws.keys(LAKE, "silver/") == []
    assert capsys.readouterr().err == "transform failed: vendors line 1\n"


def test_error_text_has_no_cell_values(aws, files, capsys):
    rows = list(csv.reader(io.StringIO(files["journal_lines"].decode("utf-8"))))
    column = rows[0].index("debit_cents")
    rows[1][column] = "SECRET99"
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    put_bronze(aws, files, changes={"journal_lines": out.getvalue().encode("utf-8")})
    assert main(argv()) == 1
    assert capsys.readouterr().err == "transform failed: journal_lines.debit_cents\n"


def test_report_bucket_must_be_the_lake_bucket(aws, monkeypatch, capsys):
    monkeypatch.setenv("LAKE_BUCKET", "other-bucket")
    assert main(argv()) == 1
    assert capsys.readouterr().err == (
        f"transform failed: report_bucket {LAKE!r} is not the lake bucket\n"
    )


def test_missing_bronze_file_fails(aws, files, capsys):
    put_bronze(aws, files)
    aws.s3.delete_object(
        Bucket=LAKE, Key=f"bronze/customers/batch_id={BATCH}/customers.csv"
    )
    assert main(argv()) == 1
    assert aws.keys(LAKE, "silver/") == []
    assert capsys.readouterr().err == (
        "transform failed: AWS call GetObject failed: NoSuchKey\n"
    )


def test_upload_error_fails(aws, files, capsys):
    put_bronze(aws, files)
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
    with mock.patch.object(aws.s3, "upload_file", side_effect=denied):
        assert main(argv()) == 1
    assert capsys.readouterr().err == (
        "transform failed: AWS call PutObject failed: AccessDenied\n"
    )


def test_report_bucket_check_fails_closed(aws, monkeypatch, capsys):
    monkeypatch.delenv("LAKE_BUCKET")
    assert main(argv()) == 1
    assert capsys.readouterr().err == (
        "transform failed: environment variable LAKE_BUCKET is not set\n"
    )


def test_lake_bucket_job_argument_stands_in_for_the_variable(aws, files, monkeypatch):
    put_bronze(aws, files)
    monkeypatch.delenv("LAKE_BUCKET")
    assert main(argv(BATCH, "--LAKE_BUCKET", LAKE)) == 0
    assert aws.keys(LAKE, "silver/") != []


def test_wrong_lake_bucket_argument_fails(aws, files, monkeypatch, capsys):
    put_bronze(aws, files)
    monkeypatch.delenv("LAKE_BUCKET")
    assert main(argv(BATCH, "--LAKE_BUCKET", "other-bucket")) == 1
    assert aws.keys(LAKE, "silver/") == []
    assert capsys.readouterr().err == (
        f"transform failed: report_bucket {LAKE!r} is not the lake bucket\n"
    )


def test_report_bucket_that_extends_the_lake_name_fails(aws, files, capsys):
    put_bronze(aws, files)
    other = f"{LAKE}-extra"
    args = ["--batch_id", BATCH, "--landing_bucket", LANDING, "--report_bucket", other]
    assert main(args) == 1
    assert aws.keys(LAKE, "silver/") == []
    assert capsys.readouterr().err == (
        f"transform failed: report_bucket {other!r} is not the lake bucket\n"
    )


def test_report_bucket_that_is_a_prefix_of_the_lake_name_fails(aws, capsys):
    other = LAKE[:-1]
    args = ["--batch_id", BATCH, "--landing_bucket", LANDING, "--report_bucket", other]
    assert main(args) == 1
    assert capsys.readouterr().err == (
        f"transform failed: report_bucket {other!r} is not the lake bucket\n"
    )


def test_lake_bucket_argument_with_equals_sign_is_read(aws, files, monkeypatch):
    put_bronze(aws, files)
    monkeypatch.delenv("LAKE_BUCKET")
    assert main(argv(BATCH, f"--LAKE_BUCKET={LAKE}")) == 0
    assert aws.keys(LAKE, "silver/") != []


def test_abbreviated_lake_bucket_argument_is_not_read(aws, files, monkeypatch, capsys):
    put_bronze(aws, files)
    monkeypatch.delenv("LAKE_BUCKET")
    assert main(argv(BATCH, "--LAKE", LAKE)) == 1
    assert aws.keys(LAKE, "silver/") == []
    assert capsys.readouterr().err == (
        "transform failed: environment variable LAKE_BUCKET is not set\n"
    )


def test_abbreviated_required_argument_is_refused(aws, capsys):
    args = argv()
    args[0] = "--batch"
    assert main(args) == 2
    assert "--batch_id" in capsys.readouterr().err


def test_variable_wins_over_the_job_argument(aws, files, capsys):
    put_bronze(aws, files)
    assert main(argv(BATCH, "--LAKE_BUCKET", "other-bucket")) == 0
    assert capsys.readouterr().err == ""


def test_long_error_location_is_cut(aws, files, capsys):
    put_bronze(aws, files)
    long = TransformError("x" * 300 + ": detail")
    with mock.patch("ledgerpipe.glue_job.write_parquet", side_effect=long):
        assert main(argv()) == 1
    assert capsys.readouterr().err == "transform failed: " + "x" * 200 + "\n"


class Spy(io.TextIOWrapper):
    made = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.close_calls = 0
        Spy.made.append(self)

    def close(self):
        self.close_calls += 1
        super().close()


def test_streams_are_closed_after_a_good_run(aws, files):
    put_bronze(aws, files)
    Spy.made.clear()
    with mock.patch("ledgerpipe.glue_job.io.TextIOWrapper", Spy):
        assert main(argv()) == 0
    assert len(Spy.made) == len(TABLES)
    assert all(stream.close_calls == 1 for stream in Spy.made)


def test_stream_is_closed_after_an_error(aws, files):
    put_bronze(aws, files, changes={"chart_of_accounts": b"wrong,header\n"})
    Spy.made.clear()
    with mock.patch("ledgerpipe.glue_job.io.TextIOWrapper", Spy):
        assert main(argv()) == 1
    assert len(Spy.made) == 1
    assert Spy.made[0].close_calls == 1


def test_quoted_newlines_and_non_ascii_survive(aws, files):
    rows = list(csv.reader(io.StringIO(files["vendors"].decode("utf-8"), newline="")))
    name = rows[0].index("vendor_name")
    rows[1][name] = 'Zo\u00eb "Caf\u00e9"\r\nline two\nthree \u4e2d'
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\n").writerows(rows)
    put_bronze(aws, files, changes={"vendors": out.getvalue().encode("utf-8")})
    assert main(argv()) == 0
    key = aws.keys(LAKE, silver_prefix("vendors", BATCH))[0]
    names = read_back(aws, key).column("vendor_name").to_pylist()
    assert names[0] == rows[1][name]


def test_bad_batch_id_fails(aws, capsys):
    assert main(argv("A/B")) == 1
    assert capsys.readouterr().err == (
        "transform failed: batch_id 'A/B' must match [a-z0-9-]{1,40}\n"
    )


def test_batch_id_with_a_trailing_newline_fails(aws, capsys):
    assert main(argv("abc\n")) == 1
    assert capsys.readouterr().err == (
        "transform failed: batch_id 'abc\\n' must match [a-z0-9-]{1,40}\n"
    )


def test_long_bad_batch_id_is_cut_in_the_error(aws, capsys):
    assert main(argv("A" * 100)) == 1
    err = capsys.readouterr().err
    assert repr("A" * 80) in err
    assert "A" * 81 not in err


def test_missing_argument_returns_two(aws, capsys):
    assert main(["--batch_id", BATCH]) == 2
    assert "--landing_bucket" in capsys.readouterr().err


def test_script_entry_uses_the_exit_code(aws, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["glue_job.py", "--batch_id", BATCH])
    monkeypatch.delitem(sys.modules, "ledgerpipe.glue_job")
    with pytest.raises(SystemExit) as stop:
        runpy.run_module("ledgerpipe.glue_job", run_name="__main__")
    assert stop.value.code == 2
