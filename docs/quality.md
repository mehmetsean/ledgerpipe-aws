# Quality checks

`ledgerpipe.quality.run_checks` takes the rows of each table and returns one `CheckResult` per check and table. `failed_rows` is the number of failing rows (for `entry_balanced` the number of failing entries). `sample_ids` holds up to five of the smallest failing keys, sorted, so the same input gives the same report. A table missing from the input gets one `table_present` result with `failed_rows` 1 and no other result. For `table_present` and `table_not_empty` the single sample is the table name. Samples longer than 80 characters are cut. A foreign key is not checked when its parent table is missing.

`is_blocking` is true when any error-level result has `failed_rows` above zero. Warn-level results are reported and never block.

The header check is not here. `landing.read_table` raises `LandingError` on a wrong header, so the rows given to `run_checks` already have the schema columns. A row without a schema column, or with a cell that is not text, raises `QualityError`. Memory grows with the number of distinct keys, because key sets are kept for the primary key, foreign key and entry checks.

| Check | Severity | Applies to | Failed row is |
| --- | --- | --- | --- |
| `table_present` | error | every table | the missing table |
| `table_not_empty` | error | every table | the empty table |
| `primary_key_not_null` | error | every table | a row with an empty key column |
| `primary_key_unique` | error | every table | a row whose key was seen before |
| `foreign_key_resolves` | error | tables with foreign keys | a row whose key is not in the parent table |
| `integer_cents_parse` | error | tables with integer columns | a row with a cell that is not an integer |
| `amount_not_negative` | error | `journal_lines`, `ap_invoices`, `ap_payments`, `ar_invoices`, `ar_receipts` | a row with a negative cell |
| `date_parse` | error | tables with date columns | a row with a date cell that is not a real `YYYY-MM-DD` date, or an empty required date |
| `line_one_sided` | error | `journal_lines` | a line whose `debit_cents` and `credit_cents` are both above zero |
| `period_format` | error | `journal_lines` | a row whose `period` is not `YYYY-MM` |
| `entry_balanced` | error | `journal_lines` | an entry whose debits differ from its credits |
| `subledger_ties_to_entry` | error | `ap_invoices`, `ap_payments`, `ar_invoices`, `ar_receipts` | a row whose `amount_cents` differs from the sum of `debit_cents` of its entry |
| `duplicate_payment` | warn | `ap_payments` | a payment with the same vendor, invoice and amount as an earlier one |

`amount_not_negative` names its columns: `debit_cents` and `credit_cents` of `journal_lines`, and `amount_cents` of the four subledger tables. The `amount_cents` columns of `bank_transactions` and `reconciling_items` may be negative and are not checked. The seed 42 test asserts that a real bank amount is negative. `primary_key_not_null` tests for the empty string only, so a key of spaces passes.

An integer cell has one to 18 digits with an optional minus sign. Anything else, including a longer number, an empty cell, a plus sign or a space, fails `integer_cents_parse` and counts as zero in the balance and tie sums, and `integer_cents_parse` blocks the batch anyway. A subledger row whose `je_id` is not in `journal_lines` fails `foreign_key_resolves` only, not the tie check.

`date_parse` uses the same date rule as the transform (`schema.parse_date`). The required dates are `posting_date`, `invoice_date`, `due_date`, `payment_date` and `receipt_date`. An empty `bank_date`, `gl_date` or `month_end` passes this check (an empty `month_end` is part of a key and fails `primary_key_not_null`). A row counts once, however many of its dates are wrong.

`line_one_sided` reads only cells that parse as integers. A line with zero on both sides passes.

## Not checked

The month of `posting_date` is not compared with `period`. synthbiz books accruals with a posting date in the month after their period, so a clean batch has such lines, and a check would reject it. `tests/test_quality.py` asserts 22 such lines for `--seed 42 --months 12 --size small` and that the batch is not blocked. To see them (it prints `22 Accrual 1`, where 1 means the posting month is later), generate a batch with `python -m synthbiz generate --seed 42 --months 12 --size small --format csv --out DIR` and run `awk -F, 'NR>1 && substr($4,1,7)!=$5 {print $9, (substr($4,1,7)>$5)}' DIR/journal_lines.csv | sort | uniq -c`.

## Planted errors

`planting.plant` plants unbalanced entries (one cent more on a line whose `credit_cents` is zero), orphan foreign keys, duplicate keys, bad periods and negative amounts. The checks find them as follows.

- `entry_balanced` fails once per unbalanced entry.
- `foreign_key_resolves` on `journal_lines` fails once per orphan line.
- `primary_key_unique` on `customers` fails once per duplicated row.
- `period_format` fails once per bad period.
- `amount_not_negative` on `ap_invoices` fails once per negated invoice.
- `subledger_ties_to_entry` fails on each negated invoice (its amount no longer equals the debit total) and on each subledger row that points at an unbalanced entry (the entry has one cent more in debits). The test counts these rows with its own code and compares.

A synthbiz batch made with `--seed 42 --months 12 --size small` has no error-level failure, and `tests/test_quality.py` asserts it. It has `duplicate_payment` warnings. To count the labeled exact duplicates, run `python -m synthbiz generate --seed 42 --months 12 --size small --format csv --out DIR` and then `grep -c exact_duplicate_payment DIR/labels.csv`.

Near and typo duplicate payments (`near_duplicate_payment` and `typo_duplicate_payment` in `labels.csv`) are not caught.

Check it: `make all` runs `tests/test_quality.py`.

Decision support only. Not legal, tax, accounting or assurance advice, and no guarantee of compliance. The checks run on synthetic data.
