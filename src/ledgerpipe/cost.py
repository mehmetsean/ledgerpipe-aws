import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import date
from decimal import ROUND_CEILING, Decimal, InvalidOperation, localcontext
from pathlib import Path

LABEL = "Estimate from a dated price file and local usage. Not a bill."
DEFAULT_PRICES_PATH = Path(__file__).resolve().parents[2] / "prices.toml"
MAX_EXPONENT = 30
PRECISION = 120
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
SOURCE_PREFIX = "https://aws.amazon.com/"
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
    if number < 0:
        raise CostError(f"{name}: must not be negative, got {_shown(value)}")
    if number.adjusted() > MAX_EXPONENT:
        raise CostError(f"{name}: too large, got {_shown(value)}")
    return number


def _check_count(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CostError(f"{name}: expected an integer, got {_shown(value)}")
    _check_decimal(name, value)
    return value


def _check_text(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise CostError(f"{name}: expected text, got {_shown(value)}")
    if not value.strip() or "\x00" in value:
        raise CostError(f"{name}: must not be blank or contain NUL")
    return value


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
        if not self.source.startswith(SOURCE_PREFIX):
            raise CostError(f"source: must start with {SOURCE_PREFIX}")
        if not isinstance(self.date_read, date):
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


@dataclass(frozen=True)
class RunUsage:
    lambda_gb_seconds: Decimal
    lambda_requests: int
    sfn_transitions: int
    glue_dpu_seconds: Decimal
    athena_bytes: Sequence[int]
    s3_puts: int
    s3_gets: int

    def __post_init__(self) -> None:
        _check_decimal("lambda_gb_seconds", self.lambda_gb_seconds)
        _check_decimal("glue_dpu_seconds", self.glue_dpu_seconds)
        for key in ("lambda_requests", "sfn_transitions", "s3_puts", "s3_gets"):
            _check_count(key, getattr(self, key))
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


def _parse_line(name: str, table: object) -> PriceLine:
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
        try:
            numbers[key] = Decimal(text.strip())
        except InvalidOperation:
            raise CostError(f"{name}.{key}: not a number, got {_shown(text)}") from None
    raw_date = _check_text(f"{name}.date_read", table["date_read"])
    try:
        read_on = date.fromisoformat(raw_date)
    except ValueError:
        raise CostError(
            f"{name}.date_read: not a date, got {_shown(raw_date)}"
        ) from None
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


def parse_prices(text: str) -> Prices:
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
    return Prices(**{name: _parse_line(name, data[name]) for name in names})


def load_prices(path: Path = DEFAULT_PRICES_PATH) -> Prices:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise CostError(f"prices file {path}: not valid UTF-8") from None
    except OSError as error:
        raise CostError(
            f"prices file {path}: cannot read ({type(error).__name__})"
        ) from None
    return parse_prices(text)


def _round_up(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def _item(name: str, quantity: Decimal, unit: str, line: PriceLine) -> CostItem:
    return CostItem(name, quantity, unit, quantity * line.price / line.per)


def estimate(usage: RunUsage, prices: Prices) -> CostEstimate:
    with localcontext() as context:
        context.prec = PRECISION
        glue = Decimal(usage.glue_dpu_seconds)
        if glue > 0:
            glue = max(glue, prices.glue_dpu_second.minimum)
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


def as_text(result: CostEstimate) -> str:
    rows = [result.label]
    for item in result.items:
        rows.append(f"{item.name}: {item.quantity:f} {item.unit} = {item.cost:f} USD")
    rows.append(f"run total: {result.run_total:f} USD")
    for item in result.fixed_monthly:
        rows.append(f"fixed monthly {item.name}: {item.cost:f} USD per month")
    return "\n".join(rows)
