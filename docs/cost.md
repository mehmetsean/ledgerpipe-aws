# Cost estimate

`ledgerpipe.cost.estimate` turns one run of usage numbers into an itemized estimate. It is an estimate from a dated price file and local usage. It is not a bill, and the usage numbers are not AWS measurements.

## Price file

`prices.toml` has one table per price. Each table has `price`, `per`, `minimum`, `round_to`, `source`, `region`, `date_read` and `note`. The cost of a quantity is `quantity * price / per`. Numbers are text, so no float is involved, and the math uses `Decimal`.

`source` is an AWS pricing page, `date_read` is the day the page was read and `region` is the region of the price. `note` says what was read on the page. A note of "check source" means the figure was not confirmed on the page and must be checked before use. The Athena and Glue notes list which parts were confirmed.

`load_prices` raises `CostError` for a missing file, bad UTF-8, bad TOML, a missing or unknown table or key, a value of the wrong type, a negative, non-finite or very large number, a zero `per`, a source outside `https://aws.amazon.com/` and a bad date.

## Rules in the estimate

- Athena: each query is billed at least `minimum` bytes (10485760) and is rounded up to a multiple of `round_to` (1048576). A query that scans nothing still bills the minimum.
- Glue: a run with DPU seconds above zero is billed at least `minimum` DPU seconds (60). The minimum assumes one DPU. A run with zero DPU seconds costs nothing.
- Lambda, Step Functions and S3 are `quantity * price / per`.
- The KMS key is a fixed monthly item. It is listed in `fixed_monthly` and is not part of `run_total`.

## Checks

`tests/test_cost.py` has a hand-computed total for one fixed usage, tests at one byte below, at and one byte above the Athena minimum, a test of the largest accepted value, and hypothesis tests: cost never falls when usage grows, Athena cost is additive over queries, and zero usage gives zero run cost with the KMS key apart. Run it with `pytest tests/test_cost.py`.

## Limits

- Only one region and one date are in the file. Free tiers, volume tiers and taxes are not modeled.
- The Athena price per TB assumes a TB of 10^12 bytes. That is not confirmed on the page.
- `cost.py` needs Python 3.11 or newer, so it is not part of the Python 3.9 check.
