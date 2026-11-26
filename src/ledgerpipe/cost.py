import re
import stat
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import date
from decimal import (
    ROUND_CEILING,
    ROUND_HALF_UP,
    Decimal,
    localcontext,
)
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

LABEL = "Estimate from a dated price file and local usage. Not a bill."
DEFAULT_PRICES_PATH = Path(__file__).resolve().parents[2] / "prices.toml"
MAX_FILE_BYTES = 65536
MAX_DIGITS = 30
MAX_EXPONENT = 30
ZERO_EXPONENT = 60
PRECISION = 120
SHOWN_PLACES = Decimal("0.0000000001")
SHOWN_ROUNDING = ROUND_HALF_UP
LINE_KEYS = (
    "price",
    "per",
    "minimum",
    "round_to",
    "source",
    "region",
    "date_read",
    "note",
)
NUMBER_KEYS = ("price", "per", "minimum", "round_to")
TEXT_KEYS = ("source", "region", "note")
NUMBER_TEXT = re.compile(r"[0-9]{1,40}(\.[0-9]{1,40})?")
HIDDEN = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
SOURCE_HOST = "aws.amazon.com"
SOURCE_RULE = "must be an https://aws.amazon.com/ page address"
SHOWN = 80


class CostError(ValueError):
    pass


def _shown(value: object) -> str:
    return repr(value)[:SHOWN]


def _check_decimal(name: str, value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise CostError(f"{name}: expected a number, got {_shown(value)}")
    number = Decimal(value)
    if not number.is_finite():
        raise CostError(f"{name}: must be finite, got {_shown(value)}")
    if number < 0 or number.is_signed():
        raise CostError(f"{name}: must not be negative, got {_shown(value)}")
    if len(number.as_tuple().digits) > MAX_DIGITS:
        raise CostError(f"{name}: too many digits, got {_shown(value)}")
    if number == 0:
        if abs(int(number.as_tuple().exponent)) > ZERO_EXPONENT:
            raise CostError(f"{name}: exponent out of range, got {_shown(value)}")
        return number
    if number.adjusted() > MAX_EXPONENT:
        raise CostError(f"{name}: too large, got {_shown(value)}")
    if number.adjusted() < -MAX_EXPONENT:
        raise CostError(f"{name}: too small, got {_shown(value)}")
    return number


def _check_count(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CostError(f"{name}: expected an integer, got {_shown(value)}")
    _check_decimal(name, value)
    return value


def _check_text(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise CostError(f"{name}: expected text, got {_shown(value)}")
    if not value.strip():
        raise CostError(f"{name}: must not be blank")
    for char in value:
        if unicodedata.category(char) in HIDDEN:
            raise CostError(f"{name}: must not contain control or hidden characters")
    return value


def _check_source(value: str) -> None:
    try:
        parts = urlsplit(value)
    except ValueError:
        raise CostError(f"source: {SOURCE_RULE}") from None
    segments = parts.path.split("/")
    bad = (
        parts.scheme != "https"
        or parts.netloc != SOURCE_HOST
        or parts.query != ""
        or parts.fragment != ""
        or "%" in parts.path
        or "\\" in value
        or any(char.isspace() for char in value)
        or "." in segments
        or ".." in segments
    )
    if bad:
        raise CostError(f"source: {SOURCE_RULE}")


@dataclass(frozen=True)
class PriceLine:
    price: Decimal
    per: Decimal
    minimum: Decimal
    round_to: Decimal
    source: str
    region: str
    date_read: date
    note: str

    def __post_init__(self) -> None:
        for key in NUMBER_KEYS:
            _check_decimal(key, getattr(self, key))
        if self.per <= 0:
            raise CostError("per: must be above zero")
        if self.round_to <= 0:
            raise CostError("round_to: must be above zero")
        for key in TEXT_KEYS:
            _check_text(key, getattr(self, key))
        _check_source(self.source)
        if type(self.date_read) is not date:
            raise CostError(f"date_read: expected a date, got {_shown(self.date_read)}")


@dataclass(frozen=True)
class Prices:
    lambda_gb_second: PriceLine
    lambda_request: PriceLine
    sfn_transition: PriceLine
    glue_dpu_second: PriceLine
    athena_scan: PriceLine
    s3_put: PriceLine
    s3_get: PriceLine
    kms_key_month: PriceLine

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if not isinstance(value, PriceLine):
                raise CostError(
                    f"{field.name}: expected a price line, got {_shown(value)}"
                )


@dataclass(frozen=True)
class RunUsage:
    lambda_gb_seconds: Decimal
    lambda_requests: int
    sfn_transitions: int
    glue_dpu_seconds: Decimal
    glue_capacity_dpu: Decimal
    athena_bytes: Sequence[int]
    s3_puts: int
    s3_gets: int

    def __post_init__(self) -> None:
        _check_decimal("lambda_gb_seconds", self.lambda_gb_seconds)
        _check_decimal("glue_dpu_seconds", self.glue_dpu_seconds)
        if _check_decimal("glue_capacity_dpu", self.glue_capacity_dpu) == 0:
            raise CostError(
                f"glue_capacity_dpu: must be above zero, got "
                f"{_shown(self.glue_capacity_dpu)}"
            )
        for key in ("lambda_requests", "sfn_transitions", "s3_puts", "s3_gets"):
            _check_count(key, getattr(self, key))
        if not isinstance(self.athena_bytes, (list, tuple)):
            raise CostError(
                f"athena_bytes: expected a list of integers, got "
                f"{_shown(self.athena_bytes)}"
            )
        queries = tuple(self.athena_bytes)
        for size in queries:
            _check_count("athena_bytes", size)
        object.__setattr__(self, "athena_bytes", queries)


@dataclass(frozen=True)
class CostItem:
    name: str
    quantity: Decimal
    unit: str
    cost: Decimal


@dataclass(frozen=True)
class CostEstimate:
    items: tuple[CostItem, ...]
    fixed_monthly: tuple[CostItem, ...]
    run_total: Decimal
    label: str = LABEL


def _parse_line(name: str, table: object, today: date) -> PriceLine:
    if not isinstance(table, dict):
        raise CostError(f"{name}: expected a table, got {_shown(table)}")
    for key in LINE_KEYS:
        if key not in table:
            raise CostError(f"{name}: missing key {key}")
    for key in table:
        if key not in LINE_KEYS:
            raise CostError(f"{name}: unknown key {_shown(key)}")
    numbers = {}
    for key in NUMBER_KEYS:
        text = _check_text(f"{name}.{key}", table[key])
        if not NUMBER_TEXT.fullmatch(text):
            raise CostError(f"{name}.{key}: not a number, got {_shown(text)}")
        numbers[key] = Decimal(text)
    raw_date = _check_text(f"{name}.date_read", table["date_read"])
    try:
        read_on = date.fromisoformat(raw_date)
    except ValueError:
        raise CostError(
            f"{name}.date_read: not a date, got {_shown(raw_date)}"
        ) from None
    if read_on > today:
        raise CostError(f"{name}.date_read: is in the future, got {_shown(raw_date)}")
    try:
        return PriceLine(
            source=table["source"],
            region=table["region"],
            date_read=read_on,
            note=table["note"],
            **numbers,
        )
    except CostError as error:
        raise CostError(f"{name}.{error}") from None


def parse_prices(text: str, today: Optional[date] = None) -> Prices:
    if today is not None and type(today) is not date:
        raise CostError(f"today: expected a date, got {_shown(today)}")
    now = today if today is not None else date.today()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise CostError(f"prices file is not valid TOML: {error}") from None
    names = tuple(field.name for field in fields(Prices))
    for name in names:
        if name not in data:
            raise CostError(f"prices file: missing table {name}")
    for name in data:
        if name not in names:
            raise CostError(f"prices file: unknown table {_shown(name)}")
    return Prices(**{name: _parse_line(name, data[name], now) for name in names})


def load_prices(
    path: Path = DEFAULT_PRICES_PATH, today: Optional[date] = None
) -> Prices:
    try:
        if not stat.S_ISREG(Path(path).stat().st_mode):
            raise CostError(f"prices file {path}: not a regular file")
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise CostError(
            f"prices file {path}: cannot read ({type(error).__name__})"
        ) from None
    if len(raw) > MAX_FILE_BYTES:
        raise CostError(f"prices file {path}: larger than {MAX_FILE_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CostError(f"prices file {path}: not valid UTF-8") from None
    return parse_prices(text, today)


def _round_up(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def _item(name: str, quantity: Decimal, unit: str, line: PriceLine) -> CostItem:
    shown = Decimal(f"{quantity.normalize():f}")
    return CostItem(name, shown, unit, quantity * line.price / line.per)


def estimate(usage: RunUsage, prices: Prices) -> CostEstimate:
    try:
        return _estimate(usage, prices)
    except ArithmeticError as error:
        raise CostError(f"estimate: {type(error).__name__}") from None


def _estimate(usage: RunUsage, prices: Prices) -> CostEstimate:
    with localcontext() as context:
        context.prec = PRECISION
        glue = Decimal(usage.glue_dpu_seconds)
        if glue > 0:
            seconds = prices.glue_dpu_second.minimum
            glue = max(glue, seconds * usage.glue_capacity_dpu)
        line = prices.athena_scan
        billed = sum(
            (
                _round_up(max(Decimal(size), line.minimum), line.round_to)
                for size in usage.athena_bytes
            ),
            Decimal(0),
        )
        items = (
            _item(
                "lambda_gb_seconds",
                Decimal(usage.lambda_gb_seconds),
                "GB-second",
                prices.lambda_gb_second,
            ),
            _item(
                "lambda_requests",
                Decimal(usage.lambda_requests),
                "request",
                prices.lambda_request,
            ),
            _item(
                "sfn_transitions",
                Decimal(usage.sfn_transitions),
                "transition",
                prices.sfn_transition,
            ),
            _item("glue_dpu_seconds", glue, "DPU-second", prices.glue_dpu_second),
            _item("athena_bytes", billed, "byte", line),
            _item("s3_puts", Decimal(usage.s3_puts), "request", prices.s3_put),
            _item("s3_gets", Decimal(usage.s3_gets), "request", prices.s3_get),
        )
        fixed = (_item("kms_key", Decimal(1), "key-month", prices.kms_key_month),)
        total = sum((item.cost for item in items), Decimal(0))
    return CostEstimate(items, fixed, total)


def _shown_amount(value: Decimal) -> str:
    with localcontext() as context:
        context.prec = PRECISION
        return format(value.quantize(SHOWN_PLACES, rounding=SHOWN_ROUNDING), "f")


def as_text(result: CostEstimate) -> str:
    rows = [result.label]
    for item in result.items:
        amount = _shown_amount(item.cost)
        rows.append(f"{item.name}: {item.quantity:f} {item.unit} = {amount} USD")
    rows.append(f"run total: {_shown_amount(result.run_total)} USD")
    for item in result.fixed_monthly:
        rows.append(
            f"fixed monthly {item.name}: {_shown_amount(item.cost)} USD per month"
        )
    return "\n".join(rows)


def _row(item: CostItem) -> dict[str, str]:
    return {
        "name": item.name,
        "quantity": f"{item.quantity:f}",
        "unit": item.unit,
        "cost": _shown_amount(item.cost),
    }


def as_dict(result: CostEstimate) -> dict[str, Any]:
    return {
        "label": result.label,
        "items": [_row(item) for item in result.items],
        "fixed_monthly": [_row(item) for item in result.fixed_monthly],
        "run_total": _shown_amount(result.run_total),
        "currency": "USD",
    }
