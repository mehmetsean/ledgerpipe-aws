# Cost estimate

`ledgerpipe.cost.estimate` turns one run of usage numbers into an itemized estimate. It is an estimate from a dated price file and local usage. It is not a bill, and the usage numbers are not AWS measurements.

Decision support only. Not tax or accounting advice. No guarantee that the figures match any AWS bill.

## Price file

`prices.toml` has one table per price. Each table has `price`, `per`, `minimum`, `round_to`, `source`, `region`, `date_read` and `note`. The cost of a quantity is `quantity * price / per`. Numbers are plain digit text with an optional fraction (no sign, no exponent, no padding), so no float is involved, and the math uses `Decimal`.

The file is a record that nothing reruns. `source` is an AWS pricing page, `region` is the region the price is declared for, and `date_read` is the date the file was written, not a date a program checked the page. `note` says what was read on the page. A note with "not confirmed: check source" means the figure was written from memory and must be checked against the source before use. The region is declared, not confirmed, for every line.

`load_prices` raises `CostError` for a missing, unreadable or oversize (above 65536 bytes) file, a path that is not a regular file, bad UTF-8, bad TOML, a missing or unknown table or key, a value of the wrong type, a number that is not plain digit text, a number with more than 30 digits or an exponent outside plus or minus 30, a zero `per` or `round_to`, a control or hidden character in any text, a source that is not an `https://aws.amazon.com/` page address (no credentials, port, query, fragment or dot segments), a bad date and a `date_read` after today. `DEFAULT_PRICES_PATH` is the `prices.toml` at the top of a source checkout. It does not work from an installed wheel, so pass a path there.

## Rules in the estimate

- Athena: each query is billed at least `minimum` bytes (10485760) and is rounded up to a multiple of `round_to` (1048576). A query that scans nothing still bills the minimum. There is no cap on the number of queries. The pricing page says a 10 MB minimum and rounding up to the nearest megabyte. It does not say whether a megabyte is 1000000 or 1048576 bytes, and the model uses 1048576.
- Athena DDL: the pricing page says there are no charges for Data Definition Language (DDL) statements (https://aws.amazon.com/athena/pricing/, read 2026-11-25). `CREATE VIEW` is such a statement, so the creation of the gold views adds nothing to `athena_bytes`. Queries that read the views later are billed and are not part of a run.
- Glue: `minimum` is a duration in seconds (60). A run with DPU seconds above zero is billed at least `minimum` times `glue_capacity_dpu` DPU seconds, where `glue_capacity_dpu` is the capacity of the job in the usage (above zero). The Terraform job sets `max_capacity` 0.0625, so its smallest bill is 60 x 0.0625 = 3.75 DPU seconds, which is 3.75 x 0.44 / 3600 = 0.0004583333 USD. A run with zero DPU seconds costs nothing.
- Lambda, Step Functions and S3 are `quantity * price / per`.
- The KMS key is a fixed monthly item. It is listed in `fixed_monthly` and is not part of `run_total`.

## Precision and display

The estimate keeps exact `Decimal` values. Math runs with 120 digits of precision. Every input number has at most 30 digits and an exponent within plus or minus 30, so a product of three inputs is exact. A division by `per` may round at the 120th digit. Any arithmetic error is raised as `CostError`.

`as_text` shows each cost rounded to 10 decimal places, rounding half up (a tie goes away from zero). `as_dict` gives the same rounded values as text for JSON; the `run_report` handler writes it into the run report when its event has a `usage` object. The run total is rounded from the exact total, not summed from rounded lines. Quantities are shown exactly, without trailing zeros. The Glue quantity is the billed one: the minimum applies only when the Glue DPU seconds are above zero.

## Checks

`tests/test_cost.py` has a hand-computed total and display text for one fixed usage, hand-written values for every price table, tests at one byte below, at and one byte above the Athena minimum, the largest accepted value, and hypothesis tests: cost never falls when usage grows, Athena cost is additive over queries, and zero other usage gives only the Athena cost with the KMS key apart. Run it with `pytest tests/test_cost.py`.

## Limits

- Only one region and one date are in the file. Free tiers, volume tiers and taxes are not modeled.
- The Athena price per TB assumes a TB of 10^12 bytes. That is not confirmed on the page.
- Glue seconds are not rounded up to a whole second.
- `cost.py` needs Python 3.12 (the `requires-python` of the project), so it is not part of the Python 3.9 check.
