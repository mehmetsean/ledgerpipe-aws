from unittest import mock

import pytest
from botocore.exceptions import ClientError
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import LAKE, LANDING, RULE, exact
from event_strategies import JSON
from fake_glue import FakeGlue, silver_tables
from ledgerpipe.handlers import clients
from ledgerpipe.handlers.common import HandlerError
from ledgerpipe.handlers.swap_silver import _existing, _periods, handler
from ledgerpipe.schema import TABLES

ONE = "batch-one"
TWO = "batch-two"
PERIODS = ["2026-01", "2026-02", "2026-03"]


@pytest.fixture
def glue(aws, monkeypatch):
    fake = FakeGlue(LAKE)
    fake.aws = aws
    monkeypatch.setitem(clients.OVERRIDES, "glue", fake)
    return fake


def event(batch_id):
    return {"batch_id": batch_id, "landing_bucket": LANDING, "report_bucket": LAKE}


def silver_keys(batch_id, periods):
    keys = []
    for table in TABLES:
        base = f"silver/{table}/batch_id={batch_id}/"
        if table == "journal_lines":
            keys += [f"{base}period={p}/part-0.parquet" for p in periods]
        else:
            keys.append(f"{base}part-0.parquet")
    return keys


def land(aws, batch_id, periods=PERIODS):
    for key in silver_keys(batch_id, periods):
        aws.s3.put_object(Bucket=LAKE, Key=key, Body=b"data")


def tag_set(aws, key):
    found = aws.s3.get_object_tagging(Bucket=LAKE, Key=key)
    return {t["Key"]: t["Value"] for t in found["TagSet"]}


def tagged_keys(aws):
    return sorted(k for k in aws.keys(LAKE, "silver/") if tag_set(aws, k))


def want_locations(batch_id, periods):
    return {
        p: f"s3://{LAKE}/silver/journal_lines/batch_id={batch_id}/period={p}/"
        for p in periods
    }


def test_first_batch_points_every_table_at_the_batch(aws, glue):
    land(aws, ONE)
    result = handler(event(ONE), None)
    for table in TABLES:
        got = glue.tables[table]["StorageDescriptor"]["Location"]
        if table != "journal_lines":
            assert got == f"s3://{LAKE}/silver/{table}/batch_id={ONE}/"
    assert glue.locations() == want_locations(ONE, PERIODS)
    assert result["batch_id"] == ONE
    assert result["tagged"] == 0
    assert tagged_keys(aws) == []


def test_previous_locations_are_returned(aws, glue):
    land(aws, ONE)
    first = handler(event(ONE), None)
    assert first["previous"]["vendors"] == [f"s3://{LAKE}/silver/vendors/"]
    assert first["previous"]["journal_lines"] == []
    land(aws, TWO)
    second = handler(event(TWO), None)
    assert second["previous"]["vendors"] == [
        f"s3://{LAKE}/silver/vendors/batch_id={ONE}/"
    ]
    assert second["previous"]["journal_lines"] == sorted(
        want_locations(ONE, PERIODS).values()
    )


def keys_without(batch_id, periods, skipped):
    skip = [f"period={p}/" for p in skipped]
    return sorted(
        k for k in silver_keys(batch_id, periods) if not any(x in k for x in skip)
    )


def test_second_batch_supersedes_the_first(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    result = handler(event(TWO), None)
    old = silver_keys(ONE, PERIODS)
    assert tagged_keys(aws) == sorted(old)
    assert result["tagged"] == len(old)
    assert tag_set(aws, old[0]) == {"superseded": "true"}
    for key in silver_keys(TWO, PERIODS):
        assert tag_set(aws, key) == {}
    assert glue.locations() == want_locations(TWO, PERIODS)


def test_period_missing_from_the_new_batch_is_left_alone(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO, ["2026-01"])
    result = handler(event(TWO), None)
    expected = want_locations(ONE, PERIODS)
    expected["2026-01"] = want_locations(TWO, ["2026-01"])["2026-01"]
    assert glue.locations() == expected
    wanted = keys_without(ONE, PERIODS, ["2026-02", "2026-03"])
    assert tagged_keys(aws) == wanted
    assert result["tagged"] == len(wanted)
    assert result["previous"]["journal_lines"] == [
        want_locations(ONE, PERIODS)["2026-01"]
    ]


def test_table_input_keeps_the_table_fields(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    table = glue.tables["vendors"]
    assert table["Parameters"] == {"EXTERNAL": "TRUE", "classification": "parquet"}
    assert table["TableType"] == "EXTERNAL_TABLE"
    before = silver_tables(LAKE)["vendors"]
    assert (
        table["StorageDescriptor"]["Columns"] == before["StorageDescriptor"]["Columns"]
    )
    assert table["DatabaseName"] == "ledger_silver"
    for name in (
        "Name",
        "Owner",
        "Retention",
        "Description",
        "PartitionKeys",
        "TableType",
        "Parameters",
    ):
        assert table[name] == before[name]
    assert "CreateTime" not in table


def test_retry_of_the_same_batch_changes_nothing(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    handler(event(TWO), None)
    state = (glue.locations(), tagged_keys(aws))
    glue.calls.clear()
    result = handler(event(TWO), None)
    assert glue.writes() == []
    assert result["tagged"] == 0
    assert all(v == [] for v in result["previous"].values())
    assert (glue.locations(), tagged_keys(aws)) == state


def test_more_than_one_hundred_partitions_use_several_calls(aws, glue):
    periods = [f"p{i:03d}" for i in range(205)]
    land(aws, ONE, periods)
    handler(event(ONE), None)
    sizes = [
        len(a["PartitionInputList"])
        for n, a in glue.calls
        if n == "BatchCreatePartition"
    ]
    assert sizes == [100, 100, 5]
    land(aws, TWO, periods)
    handler(event(TWO), None)
    sizes = [len(a["Entries"]) for n, a in glue.calls if n == "BatchUpdatePartition"]
    assert sizes == [100, 100, 5]
    assert glue.locations() == want_locations(TWO, periods)


def test_old_location_inside_the_new_prefix_is_not_tagged(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    inside = f"s3://{LAKE}/silver/journal_lines/batch_id={TWO}/period=2026-01/"
    glue.partitions["2026-02"]["StorageDescriptor"]["Location"] = inside
    handler(event(TWO), None)
    for key in silver_keys(TWO, PERIODS):
        assert tag_set(aws, key) == {}


def test_location_without_a_slash_is_accepted(aws, glue):
    land(aws, ONE)
    glue.tables["vendors"]["StorageDescriptor"]["Location"] = (
        f"s3://{LAKE}/silver/vendors/old"
    )
    aws.s3.put_object(Bucket=LAKE, Key="silver/vendors/old/a.parquet", Body=b"x")
    aws.s3.put_object(Bucket=LAKE, Key="silver/vendors/older/b.parquet", Body=b"x")
    result = handler(event(ONE), None)
    assert tagged_keys(aws) == ["silver/vendors/old/a.parquet"]
    assert result["previous"]["vendors"] == [f"s3://{LAKE}/silver/vendors/old"]


def test_missing_silver_data_changes_nothing(aws, glue):
    land(aws, ONE)
    aws.s3.delete_object(
        Bucket=LAKE, Key=f"silver/customers/batch_id={ONE}/part-0.parquet"
    )
    with pytest.raises(
        HandlerError,
        match=exact(f"silver prefix silver/customers/batch_id={ONE}/ has no files"),
    ):
        handler(event(ONE), None)
    assert glue.calls == []


def test_journal_lines_without_period_folders_changes_nothing(aws, glue):
    land(aws, ONE)
    base = f"silver/journal_lines/batch_id={ONE}/"
    for key in aws.keys(LAKE, base):
        aws.s3.delete_object(Bucket=LAKE, Key=key)
    aws.s3.put_object(Bucket=LAKE, Key=base + "part-0.parquet", Body=b"x")
    with pytest.raises(
        HandlerError, match=exact(f"silver prefix {base} has no period folders")
    ):
        handler(event(ONE), None)
    assert glue.calls == []


def test_old_location_outside_the_lake_changes_nothing(aws, glue):
    land(aws, ONE)
    glue.tables["ap_payments"]["StorageDescriptor"]["Location"] = "s3://elsewhere/x/"
    with pytest.raises(
        HandlerError,
        match=exact(
            f"location 's3://elsewhere/x/' is not under s3://{LAKE}/silver/ap_payments/"
        ),
    ):
        handler(event(ONE), None)
    assert glue.writes() == []


def test_old_location_in_another_table_changes_nothing(aws, glue):
    land(aws, ONE)
    other = f"s3://{LAKE}/silver/vendors/batch_id=old/"
    glue.tables["ap_payments"]["StorageDescriptor"]["Location"] = other
    message = f"location {other!r} is not under s3://{LAKE}/silver/ap_payments/"
    with pytest.raises(HandlerError, match=exact(message)):
        handler(event(ONE), None)
    assert glue.writes() == []


def test_old_location_in_another_folder_changes_nothing(aws, glue):
    land(aws, ONE)
    other = f"s3://{LAKE}/bronze/vendors/"
    glue.tables["vendors"]["StorageDescriptor"]["Location"] = other
    with pytest.raises(HandlerError, match="is not under"):
        handler(event(ONE), None)
    assert glue.writes() == []


def test_failed_update_then_retry_finishes_the_swap(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    real = glue.update_table
    seen = []

    def flaky(**args):
        seen.append(args["TableInput"]["Name"])
        if len(seen) == 3:
            raise ClientError(
                {"Error": {"Code": "InternalServiceException"}}, "UpdateTable"
            )
        return real(**args)

    with mock.patch.object(glue, "update_table", side_effect=flaky):
        with pytest.raises(
            HandlerError,
            match=exact("AWS call UpdateTable failed: InternalServiceException"),
        ):
            handler(event(TWO), None)
    done = [
        t
        for t in TABLES
        if f"batch_id={TWO}" in glue.tables[t]["StorageDescriptor"]["Location"]
    ]
    assert len(done) == 2
    handler(event(TWO), None)
    for table in TABLES:
        if table != "journal_lines":
            location = glue.tables[table]["StorageDescriptor"]["Location"]
            assert location == f"s3://{LAKE}/silver/{table}/batch_id={TWO}/"
    assert tagged_keys(aws) == sorted(silver_keys(ONE, PERIODS))


def test_failed_tagging_is_not_repeated_by_a_retry(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    denied = ClientError({"Error": {"Code": "AccessDenied"}}, "PutObjectTagging")
    with mock.patch.object(aws.s3, "put_object_tagging", side_effect=denied):
        with pytest.raises(
            HandlerError, match=exact("AWS call PutObjectTagging failed: AccessDenied")
        ):
            handler(event(TWO), None)
    handler(event(TWO), None)
    first = f"silver/chart_of_accounts/batch_id={ONE}/part-0.parquet"
    rest = sorted(set(silver_keys(ONE, PERIODS)) - {first})
    assert tagged_keys(aws) == rest


def test_partition_create_errors_are_reported(aws, glue):
    land(aws, ONE)
    with mock.patch.object(
        glue, "batch_create_partition", return_value={"Errors": [{}]}
    ):
        with pytest.raises(
            HandlerError,
            match=exact("Glue batch_create_partition failed for 1 partitions"),
        ):
            handler(event(ONE), None)


def test_partition_update_errors_are_reported(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    land(aws, TWO)
    with mock.patch.object(
        glue, "batch_update_partition", return_value={"Errors": [{}, {}]}
    ):
        with pytest.raises(
            HandlerError,
            match=exact("Glue batch_update_partition failed for 2 partitions"),
        ):
            handler(event(TWO), None)


def test_missing_table_is_an_aws_failure(aws, glue):
    land(aws, ONE)
    del glue.tables["bank_transactions"]
    with pytest.raises(
        HandlerError, match=exact("AWS call GetTable failed: EntityNotFoundException")
    ):
        handler(event(ONE), None)
    assert glue.writes() == []


def test_bad_batch_id_is_refused(aws, glue):
    bad = {**event(ONE), "batch_id": "A/B"}
    with pytest.raises(HandlerError, match=exact(f"batch_id 'A/B' must match {RULE}")):
        handler(bad, None)


def test_lake_bucket_must_match_the_environment(aws, glue):
    bad = {**event(ONE), "report_bucket": "other-bucket"}
    with pytest.raises(
        HandlerError,
        match=exact("report_bucket 'other-bucket' is not the configured bucket"),
    ):
        handler(bad, None)


def test_environment_variable_is_required(aws, glue, monkeypatch):
    monkeypatch.delenv("LANDING_BUCKET")
    with pytest.raises(
        HandlerError, match=exact("environment variable LANDING_BUCKET is not set")
    ):
        handler(event(ONE), None)


def test_same_bucket_twice_is_refused(aws, glue, monkeypatch):
    monkeypatch.setenv("LANDING_BUCKET", LAKE)
    bad = {**event(ONE), "landing_bucket": LAKE}
    with pytest.raises(
        HandlerError,
        match=exact("landing_bucket and report_bucket must be different buckets"),
    ):
        handler(bad, None)


def test_missing_field_is_refused(aws, glue):
    bad = {"batch_id": ONE, "report_bucket": LAKE}
    with pytest.raises(
        HandlerError, match=exact("landing_bucket is missing or not text")
    ):
        handler(bad, None)


def test_event_must_be_an_object(aws, glue):
    with pytest.raises(HandlerError, match=exact("event must be an object")):
        handler([], None)


@settings(max_examples=200)
@given(random=JSON)
def test_random_events_raise_only_handler_error(random):
    with pytest.raises(HandlerError):
        handler(random, None)


period_text = st.from_regex(r"[a-z0-9][a-z0-9._-]{0,10}", fullmatch=True)


@settings(max_examples=15, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    first=st.sets(period_text, min_size=1, max_size=5),
    second=st.sets(period_text, min_size=1, max_size=5),
)
def test_every_partition_points_at_the_latest_batch(glue, first, second):
    glue.partitions.clear()
    for key in glue.aws.keys(LAKE, "silver/"):
        glue.aws.s3.delete_object(Bucket=LAKE, Key=key)
    for table in TABLES:
        location = f"s3://{LAKE}/silver/{table}/"
        glue.tables[table]["StorageDescriptor"]["Location"] = location
    land(glue.aws, ONE, sorted(first))
    handler(event(ONE), None)
    land(glue.aws, TWO, sorted(second))
    handler(event(TWO), None)
    expected = want_locations(ONE, first)
    expected.update(want_locations(TWO, second))
    assert glue.locations() == expected


def test_location_with_the_new_slash_free_value_is_not_written(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    glue.calls.clear()
    new = f"s3://{LAKE}/silver/vendors/batch_id={ONE}"
    glue.tables["vendors"]["StorageDescriptor"]["Location"] = new
    handler(event(ONE), None)
    assert glue.writes() == []


def test_partition_location_without_a_slash_is_not_written(aws, glue):
    land(aws, ONE)
    handler(event(ONE), None)
    glue.calls.clear()
    for part in glue.partitions.values():
        part["StorageDescriptor"]["Location"] = part["StorageDescriptor"][
            "Location"
        ].rstrip("/")
    result = handler(event(ONE), None)
    assert glue.writes() == []
    assert result["previous"]["journal_lines"] == []


def test_periods_need_the_exact_prefix_and_a_file():
    prefix = "silver/journal_lines/batch_id=b1/"
    keys = [
        prefix + "period=2026-01/part-0.parquet",
        prefix + "period=2026-02/",
        "x/" + prefix + "period=2026-03/part-0.parquet",
        prefix + "period=2026-04/more/part-0.parquet",
        "period=2026-05/part-0.parquet",
        prefix + "other/period=2026-06/part-0.parquet",
    ]
    assert _periods(keys, prefix) == ["2026-01", "2026-04"]


class Pages:
    def __init__(self, pages):
        self.pages = pages

    def get_paginator(self, name):
        return self

    def paginate(self, **args):
        return self.pages


def test_existing_partitions_keep_the_last_duplicate():
    first = {"Values": ["p1"], "StorageDescriptor": {"Location": "a"}}
    second = {"Values": ["p1"], "StorageDescriptor": {"Location": "b"}}
    other = {"Values": ["p2"], "StorageDescriptor": {"Location": "c"}}
    pages = Pages([{"Partitions": [first, other]}, {"Partitions": [second]}])
    found = _existing(pages, "journal_lines")
    assert found == {"p1": second, "p2": other}
