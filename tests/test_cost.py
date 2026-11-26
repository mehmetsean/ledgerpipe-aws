import os
import re
from dataclasses import fields, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerpipe.cost import (
    DEFAULT_PRICES_PATH,
    LABEL,
    MAX_FILE_BYTES,
    CostError,
    CostEstimate,
    CostItem,
    PriceLine,
    Prices,
    RunUsage,
    as_dict,
    as_text,
    estimate,
    load_prices,
    parse_prices,
)

ROOT = Path(__file__).resolve().parent.parent
GOOD = DEFAULT_PRICES_PATH.read_text(encoding="utf-8")
TODAY = date(2026, 11, 25)
PRICES = parse_prices(GOOD, TODAY)
MAX_VALUE = 10**30 - 1
MIN_BYTES = 10485760
MEGABYTE = 1048576
SOURCE_ERROR = "source: must be an https://aws.amazon.com/ page address"
HIDDEN_ERROR = "must not contain control or hidden characters"


def usage(**changes):
    base = {
        "lambda_gb_seconds": Decimal(0),
        "lambda_requests": 0,
        "sfn_transitions": 0,
        "glue_dpu_seconds": Decimal(0),
        "glue_capacity_dpu": Decimal(1),
        "athena_bytes": [],
        "s3_puts": 0,
        "s3_gets": 0,
    }
    base.update(changes)
    return RunUsage(**base)


def item(result, name):
    return [i for i in result.items if i.name == name][0]


def block_of(name):
    start = GOOD.index(f"[{name}]")
    end = GOOD.find("\n[", start + 1)
    return GOOD[start:] if end == -1 else GOOD[start:end]


def s3_get_edit(old, new):
    block = block_of("s3_get")
    assert old in block
    return GOOD.replace(block, block.replace(old, new, 1), 1)


def fails(text, message, today=TODAY):
    with pytest.raises(CostError, match=re.escape(message)):
        parse_prices(text, today)


def good_line(**changes):
    return replace(PRICES.s3_get, **changes)


def unchecked_line(**changes):
    made = object.__new__(PriceLine)
    for field in fields(PriceLine):
        value = changes.get(field.name, getattr(PRICES.s3_get, field.name))
        object.__setattr__(made, field.name, value)
    return made


TABLES = (
    "lambda_gb_second",
    "lambda_request",
    "sfn_transition",
    "glue_dpu_second",
    "athena_scan",
    "s3_put",
    "s3_get",
    "kms_key_month",
)


def test_default_path_is_the_file_next_to_src_in_a_checkout():
    assert DEFAULT_PRICES_PATH == ROOT / "prices.toml"
    assert DEFAULT_PRICES_PATH.is_file()


def test_default_file_loads_with_real_clock():
    assert load_prices() == PRICES


@pytest.mark.parametrize(
    ("table", "price", "per", "minimum", "round_to", "url"),
    [
        ("lambda_gb_second", "0.0000166667", "1", "0", "1", "lambda/pricing/"),
        ("lambda_request", "0.20", "1000000", "0", "1", "lambda/pricing/"),
        ("sfn_transition", "0.025", "1000", "0", "1", "step-functions/pricing/"),
        ("glue_dpu_second", "0.44", "3600", "60", "1", "glue/pricing/"),
        (
            "athena_scan",
            "5.00",
            "1000000000000",
            "10485760",
            "1048576",
            "athena/pricing/",
        ),
        ("s3_put", "0.005", "1000", "0", "1", "s3/pricing/"),
        ("s3_get", "0.0004", "1000", "0", "1", "s3/pricing/"),
        ("kms_key_month", "1.00", "1", "0", "1", "kms/pricing/"),
    ],
)
def test_each_table_matches_hand_written_values(
    table, price, per, minimum, round_to, url
):
    line = getattr(PRICES, table)
    assert line.price == Decimal(price)
    assert line.per == Decimal(per)
    assert line.minimum == Decimal(minimum)
    assert line.round_to == Decimal(round_to)
    assert line.source == "https://aws.amazon.com/" + url
    assert line.region == "us-east-1"
    assert line.date_read == date(2026, 11, 25)


def test_every_table_is_covered_by_the_hand_written_list():
    assert tuple(f.name for f in fields(Prices)) == TABLES


def test_unconfirmed_notes_do_not_look_confirmed():
    seen = 0
    for name in TABLES:
        note = getattr(PRICES, name).note
        if "check source" in note:
            seen += 1
            assert "not confirmed: check source" in note
    assert seen == 4


def test_docs_state_the_numbers_in_the_price_file():
    doc = (ROOT / "docs" / "cost.md").read_text(encoding="utf-8")
    assert str(PRICES.athena_scan.minimum) == "10485760"
    assert str(PRICES.athena_scan.round_to) == "1048576"
    assert str(PRICES.glue_dpu_second.minimum) == "60"
    for number in ("10485760", "1048576", "60"):
        assert number in doc


def test_regression_hand_computed_total():
    result = estimate(
        usage(
            lambda_gb_seconds=Decimal("12.5"),
            lambda_requests=3000,
            sfn_transitions=40,
            glue_dpu_seconds=Decimal(90),
            athena_bytes=[5000000, 52428801],
            s3_puts=200,
            s3_gets=1000,
        ),
        PRICES,
    )
    assert item(result, "lambda_gb_seconds").cost == Decimal("0.00020833375")
    assert item(result, "lambda_requests").cost == Decimal("0.0006")
    assert item(result, "sfn_transitions").cost == Decimal("0.001")
    assert item(result, "glue_dpu_seconds").cost == Decimal("0.011")
    assert item(result, "athena_bytes").quantity == Decimal(63963136)
    assert item(result, "athena_bytes").cost == Decimal("0.00031981568")
    assert item(result, "s3_puts").cost == Decimal("0.001")
    assert item(result, "s3_gets").cost == Decimal("0.0004")
    assert result.run_total == Decimal("0.01452814943")
    assert as_text(result).splitlines() == [
        LABEL,
        "lambda_gb_seconds: 12.5 GB-second = 0.0002083338 USD",
        "lambda_requests: 3000 request = 0.0006000000 USD",
        "sfn_transitions: 40 transition = 0.0010000000 USD",
        "glue_dpu_seconds: 90 DPU-second = 0.0110000000 USD",
        "athena_bytes: 63963136 byte = 0.0003198157 USD",
        "s3_puts: 200 request = 0.0010000000 USD",
        "s3_gets: 1000 request = 0.0004000000 USD",
        "run total: 0.0145281494 USD",
        "fixed monthly kms_key: 1.0000000000 USD per month",
    ]


def test_as_dict_holds_the_hand_computed_values_as_text():
    result = estimate(
        usage(
            lambda_gb_seconds=Decimal("12.5"),
            lambda_requests=3000,
            sfn_transitions=40,
            glue_dpu_seconds=Decimal(90),
            athena_bytes=[5000000, 52428801],
            s3_puts=200,
            s3_gets=1000,
        ),
        PRICES,
    )

    def row(name, quantity, unit, cost):
        return {"name": name, "quantity": quantity, "unit": unit, "cost": cost}

    assert as_dict(result) == {
        "label": "Estimate from a dated price file and local usage. Not a bill.",
        "items": [
            row("lambda_gb_seconds", "12.5", "GB-second", "0.0002083338"),
            row("lambda_requests", "3000", "request", "0.0006000000"),
            row("sfn_transitions", "40", "transition", "0.0010000000"),
            row("glue_dpu_seconds", "90", "DPU-second", "0.0110000000"),
            row("athena_bytes", "63963136", "byte", "0.0003198157"),
            row("s3_puts", "200", "request", "0.0010000000"),
            row("s3_gets", "1000", "request", "0.0004000000"),
        ],
        "fixed_monthly": [row("kms_key", "1", "key-month", "1.0000000000")],
        "run_total": "0.0145281494",
        "currency": "USD",
    }


def test_as_text_rounds_half_up_not_half_even():
    made = CostEstimate(
        items=(
            CostItem("a", Decimal(1), "unit", Decimal("0.00000000025")),
            CostItem("b", Decimal(1), "unit", Decimal("0.00000000015")),
        ),
        fixed_monthly=(),
        run_total=Decimal("0.00000000045"),
    )
    assert as_text(made).splitlines() == [
        LABEL,
        "a: 1 unit = 0.0000000003 USD",
        "b: 1 unit = 0.0000000002 USD",
        "run total: 0.0000000005 USD",
    ]


def test_estimate_keeps_exact_values_while_text_rounds():
    result = estimate(usage(athena_bytes=[1]), PRICES)
    assert item(result, "athena_bytes").cost == Decimal("0.0000524288")
    assert "athena_bytes: 10485760 byte = 0.0000524288 USD" in as_text(result)
    assert "E-" not in as_text(result)


def test_fixed_monthly_is_apart_from_run_total():
    result = estimate(usage(), PRICES)
    assert [i.name for i in result.fixed_monthly] == ["kms_key"]
    assert result.fixed_monthly[0].cost == Decimal("1.00")
    assert result.run_total == 0
    assert "kms_key" not in [i.name for i in result.items]


def test_output_is_labeled_an_estimate():
    result = estimate(usage(), PRICES)
    assert result.label == LABEL
    assert "Estimate" in result.label and "Not a bill" in result.label
    assert as_text(result).splitlines()[0] == LABEL


def test_athena_minimum_boundaries():
    for size, billed in (
        (0, MIN_BYTES),
        (MIN_BYTES - 1, MIN_BYTES),
        (MIN_BYTES, MIN_BYTES),
        (MIN_BYTES + 1, MIN_BYTES + MEGABYTE),
        (MIN_BYTES + MEGABYTE, MIN_BYTES + MEGABYTE),
        (MIN_BYTES + MEGABYTE + 1, MIN_BYTES + 2 * MEGABYTE),
    ):
        result = estimate(usage(athena_bytes=[size]), PRICES)
        assert item(result, "athena_bytes").quantity == Decimal(billed), size


def test_athena_minimum_applies_to_each_query():
    result = estimate(usage(athena_bytes=[1, 2, 3]), PRICES)
    assert item(result, "athena_bytes").quantity == Decimal(3 * MIN_BYTES)
    assert item(result, "athena_bytes").cost == Decimal("0.0001572864")


def test_athena_three_queries_with_a_rounding_step():
    result = estimate(usage(athena_bytes=[10485761, 1, 20971520]), PRICES)
    assert item(result, "athena_bytes").quantity == Decimal(42991616)
    assert item(result, "athena_bytes").cost == Decimal("0.00021495808")


def test_glue_minimum_boundaries():
    for seconds, billed in (("0", 0), ("1", 60), ("59", 60), ("60", 60), ("61", 61)):
        result = estimate(usage(glue_dpu_seconds=Decimal(seconds)), PRICES)
        assert item(result, "glue_dpu_seconds").quantity == Decimal(billed), seconds


@pytest.mark.parametrize(
    ("seconds", "dpu_seconds", "billed", "cost"),
    [
        ("10", "0.625", "3.75", "0.0004583333"),
        ("59", "3.6875", "3.75", "0.0004583333"),
        ("60", "3.75", "3.75", "0.0004583333"),
        ("90", "5.625", "5.625", "0.0006875000"),
    ],
)
def test_glue_minimum_is_60_seconds_times_the_job_capacity(
    seconds, dpu_seconds, billed, cost
):
    assert Decimal(seconds) * Decimal("0.0625") == Decimal(dpu_seconds)
    made = usage(
        glue_dpu_seconds=Decimal(dpu_seconds), glue_capacity_dpu=Decimal("0.0625")
    )
    found = item(estimate(made, PRICES), "glue_dpu_seconds")
    assert found.quantity == Decimal(billed)
    assert as_dict(estimate(made, PRICES))["items"][3]["cost"] == cost


@pytest.mark.parametrize(
    ("given", "shown"),
    [("12.50", "12.5"), ("100.00", "100"), ("0.000", "0")],
)
def test_quantities_are_shown_without_trailing_zeros(given, shown):
    result = estimate(usage(lambda_gb_seconds=Decimal(given)), PRICES)
    assert as_dict(result)["items"][0]["quantity"] == shown
    assert f"lambda_gb_seconds: {shown} GB-second" in as_text(result)


def test_glue_minimum_quantity_text_has_no_trailing_zeros():
    made = usage(glue_dpu_seconds=Decimal("0.1"), glue_capacity_dpu=Decimal("0.0625"))
    result = estimate(made, PRICES)
    assert as_dict(result)["items"][3]["quantity"] == "3.75"
    assert "glue_dpu_seconds: 3.75 DPU-second" in as_text(result)


def test_glue_minimum_at_two_dpu_and_no_run():
    two = usage(glue_dpu_seconds=Decimal(1), glue_capacity_dpu=Decimal(2))
    assert item(estimate(two, PRICES), "glue_dpu_seconds").quantity == Decimal(120)
    none = usage(glue_capacity_dpu=Decimal(2))
    assert item(estimate(none, PRICES), "glue_dpu_seconds").quantity == 0


def test_exact_maximum_usage_is_accepted_and_next_value_rejected():
    big = usage(
        lambda_gb_seconds=Decimal(MAX_VALUE),
        lambda_requests=MAX_VALUE,
        sfn_transitions=MAX_VALUE,
        glue_dpu_seconds=Decimal(MAX_VALUE),
        athena_bytes=[MAX_VALUE],
        s3_puts=MAX_VALUE,
        s3_gets=MAX_VALUE,
    )
    result = estimate(big, PRICES)
    assert item(result, "s3_puts").cost == Decimal("4999999999999999999999999.999995")
    assert result.run_total > 0
    with pytest.raises(
        CostError,
        match=re.escape(
            "s3_puts: too many digits, got 1000000000000000000000000000000"
        ),
    ):
        usage(s3_puts=10**30)


def test_digit_cap_keeps_the_math_exact_inside_the_precision():
    nines = Decimal("0." + "9" * 30)
    line = good_line(price=nines, per=Decimal(1))
    prices = replace(PRICES, s3_get=line)
    result = estimate(usage(s3_gets=MAX_VALUE), prices)
    assert item(result, "s3_gets").cost == Decimal(
        "999999999999999999999999999998.000000000000000000000000000001"
    )


def test_arithmetic_error_becomes_cost_error():
    huge = unchecked_line(price=Decimal("1E+999999"), per=Decimal("1E-999999"))
    prices = replace(PRICES, s3_get=huge)
    with pytest.raises(CostError, match=re.escape("estimate: Overflow")):
        estimate(usage(s3_gets=5), prices)


@given(
    st.integers(0, 10**9),
    st.integers(0, 10**9),
    st.integers(0, 10**9),
    st.integers(0, 10**9),
    st.lists(st.integers(0, 10**12), max_size=6),
    st.integers(0, 10**9),
    st.integers(0, 10**9),
)
def test_monotonic_in_every_usage_field(a, b, c, d, queries, e, f):
    small = usage(
        lambda_gb_seconds=Decimal(a),
        lambda_requests=b,
        sfn_transitions=c,
        glue_dpu_seconds=Decimal(d),
        athena_bytes=queries,
        s3_puts=e,
        s3_gets=f,
    )
    base = estimate(small, PRICES).run_total
    grown = [
        replace(small, lambda_gb_seconds=Decimal(a) + 1),
        replace(small, lambda_requests=b + 1),
        replace(small, sfn_transitions=c + 1),
        replace(small, glue_dpu_seconds=Decimal(d) + 1),
        replace(small, athena_bytes=[*queries, 0]),
        replace(small, athena_bytes=[x + 1 for x in queries]),
        replace(small, s3_puts=e + 1),
        replace(small, s3_gets=f + 1),
    ]
    for bigger in grown:
        assert estimate(bigger, PRICES).run_total >= base
    assert estimate(grown[0], PRICES).run_total > base


@given(st.lists(st.integers(0, 10**12), max_size=8), st.lists(st.integers(0, 10**12)))
def test_athena_cost_is_additive_over_queries(left, right):
    both = item(estimate(usage(athena_bytes=left + right), PRICES), "athena_bytes")
    one = item(estimate(usage(athena_bytes=left), PRICES), "athena_bytes")
    two = item(estimate(usage(athena_bytes=right), PRICES), "athena_bytes")
    assert both.cost == one.cost + two.cost
    assert both.quantity == one.quantity + two.quantity


@given(st.lists(st.integers(0, 10**12), max_size=8))
def test_zero_other_usage_gives_only_athena_and_fixed(queries):
    result = estimate(usage(athena_bytes=queries), PRICES)
    for other in result.items:
        if other.name != "athena_bytes":
            assert other.cost == 0
    assert result.run_total == item(result, "athena_bytes").cost
    assert len(result.items) == 7
    assert result.run_total >= len(queries) * Decimal("0.0000524288")


def test_run_usage_copies_queries_into_a_tuple():
    queries = [1, 2]
    made = usage(athena_bytes=queries)
    queries.append(3)
    assert made.athena_bytes == (1, 2)


def test_many_athena_queries_have_no_cap():
    result = estimate(usage(athena_bytes=[0] * 5000), PRICES)
    assert item(result, "athena_bytes").quantity == Decimal(5000 * MIN_BYTES)


USAGE_ERRORS = [
    (
        {"glue_capacity_dpu": Decimal(0)},
        "glue_capacity_dpu: must be above zero, got Decimal('0')",
    ),
    (
        {"glue_capacity_dpu": Decimal(-1)},
        "glue_capacity_dpu: must not be negative, got Decimal('-1')",
    ),
    ({"glue_capacity_dpu": 0.0625}, "glue_capacity_dpu: expected a number, got 0.0625"),
    (
        {"lambda_gb_seconds": Decimal(-1)},
        "lambda_gb_seconds: must not be negative, got Decimal('-1')",
    ),
    (
        {"glue_dpu_seconds": Decimal("NaN")},
        "glue_dpu_seconds: must be finite, got Decimal('NaN')",
    ),
    (
        {"glue_dpu_seconds": Decimal("Infinity")},
        "glue_dpu_seconds: must be finite, got Decimal('Infinity')",
    ),
    ({"lambda_gb_seconds": 1.5}, "lambda_gb_seconds: expected a number, got 1.5"),
    ({"lambda_gb_seconds": True}, "lambda_gb_seconds: expected a number, got True"),
    (
        {"lambda_gb_seconds": Decimal("1E+31")},
        "lambda_gb_seconds: too large, got Decimal('1E+31')",
    ),
    (
        {"lambda_gb_seconds": Decimal("1E-31")},
        "lambda_gb_seconds: too small, got Decimal('1E-31')",
    ),
    (
        {"lambda_gb_seconds": Decimal("0E-61")},
        "lambda_gb_seconds: exponent out of range, got Decimal('0E-61')",
    ),
    (
        {"lambda_gb_seconds": Decimal("0E+61")},
        "lambda_gb_seconds: exponent out of range, got Decimal('0E+61')",
    ),
    (
        {"lambda_gb_seconds": Decimal("1." + "0" * 30)},
        "lambda_gb_seconds: too many digits, got Decimal('1." + "0" * 30 + "')",
    ),
    ({"lambda_requests": -1}, "lambda_requests: must not be negative, got -1"),
    ({"s3_puts": 1.5}, "s3_puts: expected an integer, got 1.5"),
    ({"s3_gets": True}, "s3_gets: expected an integer, got True"),
    (
        {"sfn_transitions": 10**30},
        "sfn_transitions: too many digits, got 1000000000000000000000000000000",
    ),
    ({"athena_bytes": [5, -1]}, "athena_bytes: must not be negative, got -1"),
    ({"athena_bytes": ["5"]}, "athena_bytes: expected an integer, got '5'"),
    ({"athena_bytes": "5"}, "athena_bytes: expected a list of integers, got '5'"),
    (
        {"athena_bytes": b"\x01\x02"},
        "athena_bytes: expected a list of integers, got b'\\x01\\x02'",
    ),
    (
        {"athena_bytes": bytearray(b"\x01")},
        "athena_bytes: expected a list of integers, got bytearray(b'\\x01')",
    ),
    ({"athena_bytes": 5}, "athena_bytes: expected a list of integers, got 5"),
    ({"athena_bytes": {1, 2}}, "athena_bytes: expected a list of integers, got {1, 2}"),
]


@pytest.mark.parametrize(("changes", "message"), USAGE_ERRORS)
def test_run_usage_rejects_bad_values(changes, message):
    with pytest.raises(CostError, match=re.escape(message)):
        usage(**changes)


LINE_ERRORS = [
    ({"price": Decimal(-1)}, "price: must not be negative, got Decimal('-1')"),
    ({"price": "0.1"}, "price: expected a number, got '0.1'"),
    ({"price": Decimal("1E+999")}, "price: too large, got Decimal('1E+999')"),
    ({"per": Decimal("1E-999")}, "per: too small, got Decimal('1E-999')"),
    ({"round_to": Decimal("1E-31")}, "round_to: too small, got Decimal('1E-31')"),
    ({"minimum": Decimal("1E+31")}, "minimum: too large, got Decimal('1E+31')"),
    ({"minimum": Decimal("NaN")}, "minimum: must be finite, got Decimal('NaN')"),
    ({"price": Decimal("-0")}, "price: must not be negative, got Decimal('-0')"),
    ({"per": Decimal(0)}, "per: must be above zero"),
    ({"round_to": Decimal(0)}, "round_to: must be above zero"),
    ({"source": "http://aws.amazon.com/s3/pricing/"}, SOURCE_ERROR),
    ({"source": 5}, "source: expected text, got 5"),
    ({"region": " "}, "region: must not be blank"),
    ({"note": 5}, "note: expected text, got 5"),
    ({"date_read": "2026-11-25"}, "date_read: expected a date, got '2026-11-25'"),
    (
        {"date_read": datetime(2026, 11, 25, 1, 2)},
        "date_read: expected a date, got datetime.datetime(2026, 11, 25, 1, 2)",
    ),
]


@pytest.mark.parametrize(("changes", "message"), LINE_ERRORS)
def test_price_line_rejects_direct_bad_values(changes, message):
    with pytest.raises(CostError, match=re.escape(message)):
        good_line(**changes)


def test_price_line_direct_good_value():
    assert good_line(price=Decimal(0)).price == 0


@pytest.mark.parametrize("name", TABLES)
def test_prices_rejects_a_non_price_line(name):
    message = f"{name}: expected a price line, got None"
    with pytest.raises(CostError, match=re.escape(message)):
        replace(PRICES, **{name: None})


def test_prices_rejects_a_dict():
    with pytest.raises(
        CostError, match=re.escape("s3_get: expected a price line, got {'price': 1}")
    ):
        replace(PRICES, s3_get={"price": 1})


@pytest.mark.parametrize(
    "source",
    [
        "https://aws.amazon.com.evil.example/s3/pricing/",
        "https://aws.amazon.com@evil.example/s3/pricing/",
        "https://user@aws.amazon.com/s3/pricing/",
        "https://aws.amazon.com:444/s3/pricing/",
        "https://evil.example/aws.amazon.com/",
        "https://aws.amazon.co/s3/pricing/",
        "https://AWS.amazon.com/s3/pricing/",
        "https://aws.amazon.com/../s3/pricing/",
        "https://aws.amazon.com/s3/./pricing/",
        "https://aws.amazon.com/%2e%2e/pricing/",
        "https://aws.amazon.com/s3/pricing/?x=1",
        "https://aws.amazon.com/s3/pricing/#x",
        "https://aws.amazon.com\\@evil.example/",
        "ftp://aws.amazon.com/s3/",
        "aws.amazon.com/s3/pricing/",
        "https://[aws.amazon.com/",
        "https://aws.amazon.com/s3/pri cing/",
        "https://aws.amazon.com/s3/pricing/ ",
    ],
)
def test_source_must_be_an_exact_aws_page_address(source):
    with pytest.raises(CostError, match=re.escape(SOURCE_ERROR)):
        good_line(source=source)


def test_source_good_address_is_accepted():
    line = good_line(source="https://aws.amazon.com/s3/pricing/")
    assert line.source == "https://aws.amazon.com/s3/pricing/"


@pytest.mark.parametrize("char", ["​", " ", " ", "\x7f", "", "\ud800", "\n", "‮"])
@pytest.mark.parametrize("field", ["region", "note"])
def test_hidden_characters_are_rejected_in_text_fields(field, char):
    message = f"{field}: {HIDDEN_ERROR}"
    with pytest.raises(CostError, match=re.escape(message)):
        good_line(**{field: "a" + char + "b"})


def test_hidden_character_in_source_is_rejected():
    with pytest.raises(CostError, match=re.escape(f"source: {HIDDEN_ERROR}")):
        good_line(source="https://aws.amazon.com/s3/​pricing/")


def test_hidden_character_from_the_file_is_rejected():
    text = s3_get_edit('region = "us-east-1"', 'region = "us-east-\\u200b1"')
    fails(text, f"s3_get.region: {HIDDEN_ERROR}")


def test_lookalike_host_from_the_file_is_rejected():
    text = s3_get_edit(
        'source = "https://aws.amazon.com/s3/pricing/"',
        'source = "https://aws.amazon.com.evil.example/s3/pricing/"',
    )
    fails(text, "s3_get." + SOURCE_ERROR)


def test_bad_toml():
    with pytest.raises(CostError, match=re.escape("prices file is not valid TOML: ")):
        parse_prices("[lambda_gb_second\nprice = ", TODAY)


def test_missing_table():
    fails(GOOD.split("[s3_get]")[0], "prices file: missing table s3_get")


def test_empty_file_is_missing_table():
    fails("", "prices file: missing table lambda_gb_second")


def test_unknown_table():
    fails(GOOD + "\n[extra]\nprice = 'x'\n", "prices file: unknown table 'extra'")


def test_table_has_wrong_shape():
    text = "s3_get = 5\n" + GOOD.replace(block_of("s3_get"), "")
    fails(text, "s3_get: expected a table, got 5")


def test_missing_key():
    fails(s3_get_edit('note = "read on page"\n', ""), "s3_get: missing key note")


def test_unknown_key():
    fails(s3_get_edit("per =", "extra = '1'\nper ="), "s3_get: unknown key 'extra'")


def test_number_field_is_not_text():
    fails(
        s3_get_edit('price = "0.0004"', "price = 5"),
        "s3_get.price: expected text, got 5",
    )


def test_number_field_is_blank():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "  "'),
        "s3_get.price: must not be blank",
    )


def test_number_field_has_nul():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "1\\u00002"'),
        f"s3_get.price: {HIDDEN_ERROR}",
    )


@pytest.mark.parametrize(
    "text",
    [
        "abc",
        "-1",
        "+1",
        "NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "1e5",
        "1_000",
        " 1",
        "1 ",
        "1.",
        ".5",
        "0x10",
        "١٢",
        "1" * 41,
    ],
)
def test_number_text_must_be_plain_digits(text):
    fails(
        s3_get_edit('price = "0.0004"', f'price = "{text}"'),
        f"s3_get.price: not a number, got {text!r}",
    )


def test_too_many_digits_in_file_number():
    text = "1" * 31
    fails(
        s3_get_edit('price = "0.0004"', f'price = "{text}"'),
        f"s3_get.price: too many digits, got Decimal('{text}')",
    )


def test_tiny_file_number_is_too_small():
    text = "0." + "0" * 31 + "1"
    fails(
        s3_get_edit('price = "0.0004"', f'price = "{text}"'),
        "s3_get.price: too small, got Decimal('1E-32')",
    )


def test_zero_per():
    fails(s3_get_edit('per = "1000"', 'per = "0"'), "s3_get.per: must be above zero")


def test_bad_date():
    fails(
        s3_get_edit('date_read = "2026-11-25"', 'date_read = "2026-13-01"'),
        "s3_get.date_read: not a date, got '2026-13-01'",
    )


def test_toml_date_value_is_rejected():
    fails(
        s3_get_edit('date_read = "2026-11-25"', "date_read = 2026-11-25"),
        "s3_get.date_read: expected text, got datetime.date(2026, 11, 25)",
    )


def test_future_date_is_rejected_and_same_day_is_accepted():
    assert parse_prices(GOOD, date(2026, 11, 25)).s3_get.date_read == TODAY
    fails(
        GOOD,
        "lambda_gb_second.date_read: is in the future, got '2026-11-25'",
        today=date(2026, 11, 24),
    )


def test_bad_source_from_file():
    fails(
        s3_get_edit(
            'source = "https://aws.amazon.com/s3/pricing/"',
            'source = "https://example.com/"',
        ),
        "s3_get." + SOURCE_ERROR,
    )


def test_blank_region():
    fails(
        s3_get_edit('region = "us-east-1"', 'region = ""'),
        "s3_get.region: must not be blank",
    )


def test_missing_file(tmp_path):
    path = tmp_path / "none.toml"
    with pytest.raises(
        CostError,
        match=re.escape(f"prices file {path}: cannot read (FileNotFoundError)"),
    ):
        load_prices(path, TODAY)


def test_directory_is_not_a_regular_file(tmp_path):
    with pytest.raises(
        CostError, match=re.escape(f"prices file {tmp_path}: not a regular file")
    ):
        load_prices(tmp_path, TODAY)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no mkfifo")
def test_fifo_is_not_a_regular_file(tmp_path):
    path = tmp_path / "pipe.toml"
    os.mkfifo(path)
    with pytest.raises(
        CostError, match=re.escape(f"prices file {path}: not a regular file")
    ):
        load_prices(path, TODAY)


@pytest.mark.skipif(not hasattr(os, "chmod"), reason="no chmod")
def test_unreadable_file(tmp_path):
    path = tmp_path / "locked.toml"
    path.write_text(GOOD, encoding="utf-8")
    path.chmod(0)
    if os.access(path, os.R_OK):
        pytest.skip("running with rights that ignore modes")
    with pytest.raises(
        CostError, match=re.escape(f"prices file {path}: cannot read (PermissionError)")
    ):
        load_prices(path, TODAY)


def test_oversize_file_is_rejected_and_the_limit_is_accepted(tmp_path):
    path = tmp_path / "big.toml"
    pad = "#" * (MAX_FILE_BYTES - len(GOOD.encode("utf-8")) - 1) + "\n"
    path.write_text(GOOD + pad, encoding="utf-8")
    assert path.stat().st_size == MAX_FILE_BYTES
    assert load_prices(path, TODAY) == PRICES
    path.write_text(GOOD + pad + "#", encoding="utf-8")
    with pytest.raises(
        CostError, match=re.escape(f"prices file {path}: larger than 65536 bytes")
    ):
        load_prices(path, TODAY)


def test_non_utf8_file(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(
        CostError, match=re.escape(f"prices file {path}: not valid UTF-8")
    ):
        load_prices(path, TODAY)


def test_file_with_bad_toml(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text("[oops", encoding="utf-8")
    with pytest.raises(CostError, match=re.escape("prices file is not valid TOML: ")):
        load_prices(path, TODAY)


@settings(max_examples=200)
@given(st.text(max_size=300))
def test_parser_only_raises_clean_errors(text):
    try:
        parse_prices(text, TODAY)
    except CostError:
        return
    raise AssertionError("random text parsed")


@settings(max_examples=200)
@given(st.sampled_from(["price", "per", "minimum", "round_to"]), st.text(max_size=12))
def test_number_values_never_escape_as_other_errors(key, value):
    block = block_of("s3_get")
    old = [row for row in block.splitlines() if row.startswith(key + " =")][0]
    changed = block.replace(old, f"{key} = {value!r}".replace("'", '"'))
    try:
        parse_prices(GOOD.replace(block, changed), TODAY)
    except CostError:
        pass


@settings(max_examples=200)
@given(st.binary(max_size=200))
def test_random_bytes_in_a_file_never_escape(tmp_path_factory, data):
    path = tmp_path_factory.mktemp("fuzz") / "p.toml"
    path.write_bytes(data)
    try:
        load_prices(path, TODAY)
    except CostError:
        pass


@pytest.mark.parametrize("today", ["2026-11-25", 20261125, datetime(2026, 11, 25)])
def test_bad_today_is_a_clean_error(today):
    fails(GOOD, "today: expected a date, got", today=today)


def test_negative_zero_usage_is_rejected():
    with pytest.raises(CostError, match=re.escape("lambda_gb_seconds: must not")):
        usage(lambda_gb_seconds=Decimal("-0"))
