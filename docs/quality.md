# Quality checks

`ledgerpipe.quality.run_checks` takes the rows of each table and returns one `CheckResult` per check and table. `failed_rows` is the number of failing rows (for `entry_balanced` the number of failing entries). `sample_ids` holds up to five of the smallest failing keys, sorted, so the same input gives the same report. A table missing from the input gets one `table_present` result with `failed_rows` 1 and no other result. A foreign key is not checked when its parent table is missing.

`is_blocking` is true when any error-level result has `failed_rows` above zero. Warn-level results are reported and never block.

The header check is not here. `landing.read_table` raises `LandingError` on a wrong header, so the rows given to `run_checks` already have the schema columns. A row without a schema column raises `QualityError`.

| Check | Severity | Applies to | Failed row is | Nearest Great Expectations name |
| --- | --- | --- | --- | --- |
| `table_present` | error | every table | the missing table | custom |
| `table_not_empty` | error | every table | the empty table | `expect_table_row_count_to_be_between` |
| `primary_key_not_null` | error | every table | a row with an empty key column | `expect_column_values_to_not_be_null` |
| `primary_key_unique` | error | every table | a row whose key was seen before | `expect_compound_columns_to_be_unique` |
| `foreign_key_resolves` | error | tables with foreign keys | a row whose key is not in the parent table | `expect_column_values_to_be_in_set` |
| `integer_cents_parse` | error | tables with integer columns | a row with a cell that is not an integer | `expect_column_values_to_match_regex` |
| `amount_not_negative` | error | `journal_lines`, `ap_invoices`, `ap_payments`, `ar_invoices`, `ar_receipts` | a row with a negative cell | `expect_column_values_to_be_between` |
| `period_format` | error | `journal_lines` | a row whose `period` is not `YYYY-MM` | `expect_column_values_to_match_regex` |
| `entry_balanced` | error | `journal_lines` | an entry whose debits differ from its credits | custom |
| `subledger_ties_to_entry` | error | `ap_invoices`, `ap_payments`, `ar_invoices`, `ar_receipts` | a row whose `amount_cents` differs from the sum of `debit_cents` of its entry | custom |
| `duplicate_payment` | warn | `ap_payments` | a payment with the same vendor, invoice and amount as an earlier one | custom |

Expectation names come from the expectation gallery at https://greatexpectations.io/expectations/. This is a text mapping. The project does not depend on Great Expectations.

`amount_not_negative` names its columns: `debit_cents` and `credit_cents` of `journal_lines`, and `amount_cents` of the four subledger tables. The `amount_cents` columns of `bank_transactions` and `reconciling_items` may be negative and are not checked.

An unparseable cell counts as zero in the balance and tie sums, and `integer_cents_parse` blocks the batch anyway. A subledger row whose `je_id` is not in `journal_lines` fails `foreign_key_resolves` only, not the tie check.

## Planted errors

`planting.plant` plants unbalanced entries, orphan foreign keys, duplicate keys, bad periods and negative amounts. The checks find them as follows.

- `entry_balanced` fails once per unbalanced entry.
- `foreign_key_resolves` on `journal_lines` fails once per orphan line.
- `primary_key_unique` on `customers` fails once per duplicated row.
- `period_format` fails once per bad period.
- `amount_not_negative` on `ap_invoices` fails once per negated invoice.
- `subledger_ties_to_entry` fails on each negated invoice (its amount no longer equals the debit total) and on each subledger row that points at an unbalanced entry (the entry has one cent more in debits). The test counts these rows with its own code and compares.

A default seed 42 batch has no error-level failure. It does have `duplicate_payment` warnings, because synthbiz plants duplicate payments on purpose.

Check it: `make all` runs `tests/test_quality.py`.
