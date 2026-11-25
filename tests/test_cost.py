import re
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerpipe.cost import (
    DEFAULT_PRICES_PATH,
    LABEL,
    CostError,
    PriceLine,
    RunUsage,
    as_text,
    estimate,
    load_prices,
    parse_prices,
)

GOOD = DEFAULT_PRICES_PATH.read_text(encoding="utf-8")
PRICES = parse_prices(GOOD)
MAX_VALUE = 10**31 - 1
MIN_BYTES = 10485760
MEGABYTE = 1048576


def usage(**changes):
    base = {
        "lambda_gb_seconds": Decimal(0),
        "lambda_requests": 0,
        "sfn_transitions": 0,
        "glue_dpu_seconds": Decimal(0),
        "athena_bytes": [],
        "s3_puts": 0,
        "s3_gets": 0,
    }
    base.update(changes)
    return RunUsage(**base)


def item(result, name):
    return [i for i in result.items if i.name == name][0]


def edit(old, new):
    assert old in GOOD
    return GOOD.replace(old, new, 1)


def s3_get_edit(old, new):
    block = GOOD.split("[s3_get]")[1].split("[kms_key_month]")[0]
    assert old in block
    return GOOD.replace(block, block.replace(old, new, 1), 1)


def fails(text, message):
    with pytest.raises(CostError, match=re.escape(message)):
        parse_prices(text)


def test_default_file_loads_with_source_region_and_date():
    assert load_prices() == PRICES
    for line in (
        PRICES.lambda_gb_second,
        PRICES.lambda_request,
        PRICES.sfn_transition,
        PRICES.glue_dpu_second,
        PRICES.athena_scan,
        PRICES.s3_put,
        PRICES.s3_get,
        PRICES.kms_key_month,
    ):
        assert line.source.startswith("https://aws.amazon.com/")
        assert line.region == "us-east-1"
        assert line.date_read == date(2026, 11, 25)
        assert line.note


def test_default_file_values_written_by_hand():
    assert PRICES.lambda_gb_second.price == Decimal("0.0000166667")
    assert PRICES.lambda_request.price == Decimal("0.20")
    assert PRICES.lambda_request.per == Decimal(1000000)
    assert PRICES.glue_dpu_second.per == Decimal(3600)
    assert PRICES.glue_dpu_second.minimum == Decimal(60)
    assert PRICES.athena_scan.minimum == Decimal(MIN_BYTES)
    assert PRICES.athena_scan.round_to == Decimal(MEGABYTE)
    assert PRICES.kms_key_month.price == Decimal("1.00")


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
    lines = as_text(result).splitlines()
    assert lines[0] == LABEL
    assert lines[-1] == "fixed monthly kms_key: 1.00 USD per month"
    assert lines[-2] == "run total: 0.0000000000 USD"


def test_as_text_has_no_exponent_notation():
    result = estimate(usage(athena_bytes=[1]), PRICES)
    lines = as_text(result).splitlines()
    assert "athena_bytes: 10485760 byte = 0.0000524288 USD" in lines
    assert "lambda_gb_seconds: 0 GB-second = 0.0000000000 USD" in lines
    assert not [x for x in lines if "E-" in x or "E+" in x]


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


def test_glue_minimum_boundaries():
    for seconds, billed in (("0", 0), ("1", 60), ("59", 60), ("60", 60), ("61", 61)):
        result = estimate(usage(glue_dpu_seconds=Decimal(seconds)), PRICES)
        assert item(result, "glue_dpu_seconds").quantity == Decimal(billed), seconds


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
    assert item(result, "s3_puts").cost == Decimal("49999999999999999999999999.999995")
    assert result.run_total > 0
    for name, value in (
        ("lambda_gb_seconds", Decimal(10**31)),
        ("lambda_requests", 10**31),
        ("athena_bytes", [10**31]),
    ):
        with pytest.raises(CostError, match=r"too large"):
            usage(**{name: value})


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
    floor = len(queries) * Decimal("0.0000524288")
    assert result.run_total >= floor


def test_run_usage_copies_queries_into_a_tuple():
    queries = [1, 2]
    made = usage(athena_bytes=queries)
    queries.append(3)
    assert made.athena_bytes == (1, 2)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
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
        ({"lambda_requests": -1}, "lambda_requests: must not be negative, got -1"),
        ({"s3_puts": 1.5}, "s3_puts: expected an integer, got 1.5"),
        ({"s3_gets": True}, "s3_gets: expected an integer, got True"),
        (
            {"sfn_transitions": 10**31},
            "sfn_transitions: too large, got 10000000000000000000000000000000",
        ),
        ({"athena_bytes": [5, -1]}, "athena_bytes: must not be negative, got -1"),
        ({"athena_bytes": ["5"]}, "athena_bytes: expected an integer, got '5'"),
    ],
)
def test_run_usage_rejects_bad_values(changes, message):
    with pytest.raises(CostError, match=re.escape(message)):
        usage(**changes)


def line(**changes):
    return replace(PRICES.s3_get, **changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"price": Decimal(-1)}, "price: must not be negative, got Decimal('-1')"),
        ({"price": "0.1"}, "price: expected a number, got '0.1'"),
        ({"per": Decimal(0)}, "per: must be above zero"),
        ({"round_to": Decimal(0)}, "round_to: must be above zero"),
        (
            {"source": "http://aws.amazon.com/s3/pricing/"},
            "source: must start with https://aws.amazon.com/",
        ),
        ({"region": " "}, "region: must not be blank or contain NUL"),
        ({"note": 5}, "note: expected text, got 5"),
        ({"date_read": "2026-11-25"}, "date_read: expected a date, got '2026-11-25'"),
    ],
)
def test_price_line_rejects_direct_bad_values(changes, message):
    with pytest.raises(CostError, match=re.escape(message)):
        line(**changes)


def test_price_line_direct_good_value():
    assert isinstance(line(price=Decimal(0)), PriceLine)


def test_bad_toml():
    with pytest.raises(CostError, match=re.escape("prices file is not valid TOML: ")):
        parse_prices("[lambda_gb_second\nprice = ")


def test_missing_table():
    fails(GOOD.split("[s3_get]")[0], "prices file: missing table s3_get")


def test_empty_file_is_missing_table():
    fails("", "prices file: missing table lambda_gb_second")


def test_unknown_table():
    fails(GOOD + "\n[extra]\nprice = 'x'\n", "prices file: unknown table 'extra'")


def test_table_has_wrong_shape():
    block = GOOD.split("[s3_get]")[1].split("[kms_key_month]")[0]
    fails(
        "s3_get = 5\n" + GOOD.replace("[s3_get]" + block, ""),
        "s3_get: expected a table, got 5",
    )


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
        "s3_get.price: must not be blank or contain NUL",
    )


def test_number_field_has_nul():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "1\\u00002"'),
        "s3_get.price: must not be blank or contain NUL",
    )


def test_number_field_is_not_a_number():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "abc"'),
        "s3_get.price: not a number, got 'abc'",
    )


def test_negative_price():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "-1"'),
        "s3_get.price: must not be negative, got Decimal('-1')",
    )


@pytest.mark.parametrize("word", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_non_finite_price(word):
    text = s3_get_edit('price = "0.0004"', f'price = "{word}"')
    with pytest.raises(
        CostError, match=r"s3_get\.price: must (be finite|not be negative)"
    ):
        parse_prices(text)


def test_nan_price_exact_text():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "NaN"'),
        "s3_get.price: must be finite, got Decimal('NaN')",
    )
    fails(
        s3_get_edit('price = "0.0004"', 'price = "Infinity"'),
        "s3_get.price: must be finite, got Decimal('Infinity')",
    )


def test_huge_price():
    fails(
        s3_get_edit('price = "0.0004"', 'price = "1e999"'),
        "s3_get.price: too large, got Decimal('1E+999')",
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


def test_bad_source():
    fails(
        s3_get_edit(
            'source = "https://aws.amazon.com/s3/pricing/"',
            'source = "https://example.com/"',
        ),
        "s3_get.source: must start with https://aws.amazon.com/",
    )


def test_blank_region():
    fails(
        s3_get_edit('region = "us-east-1"', 'region = ""'),
        "s3_get.region: must not be blank or contain NUL",
    )


def test_missing_file(tmp_path):
    path = tmp_path / "none.toml"
    with pytest.raises(
        CostError,
        match=re.escape(f"prices file {path}: cannot read (FileNotFoundError)"),
    ):
        load_prices(path)


def test_non_utf8_file(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(
        CostError, match=re.escape(f"prices file {path}: not valid UTF-8")
    ):
        load_prices(path)


def test_file_with_bad_toml(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text("[oops", encoding="utf-8")
    with pytest.raises(CostError, match=re.escape("prices file is not valid TOML: ")):
        load_prices(path)


@settings(max_examples=200)
@given(st.text(max_size=300))
def test_parser_only_raises_clean_errors(text):
    try:
        parse_prices(text)
    except CostError:
        return
    raise AssertionError("random text parsed")


@settings(max_examples=200)
@given(st.sampled_from(["price", "per", "minimum", "round_to"]), st.text(max_size=12))
def test_number_values_never_escape_as_other_errors(key, value):
    block = GOOD.split("[s3_get]")[1].split("[kms_key_month]")[0]
    old = [row for row in block.splitlines() if row.startswith(key + " =")][0]
    text = GOOD.replace(
        block, block.replace(old, f"{key} = {value!r}".replace("'", '"'))
    )
    try:
        parse_prices(text)
    except CostError:
        pass
