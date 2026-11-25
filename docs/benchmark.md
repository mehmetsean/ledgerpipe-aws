# Benchmark

The bytes tables are recomputed by `scripts/reproduce_readme.py --check`.
The timing table is a record of one run that nothing reruns.

Machine: macOS-27.2.1-arm64-arm-64bit, 10 cores, Python 3.12.13, pandas 3.1.1, pyarrow 26.0.1. Recorded 2026-11-25.

## Bytes scanned

Bytes come from Parquet metadata (compressed column chunks). Footers are
not counted, so the Parquet numbers are a lower bound. Athena's own accounting
may differ. Parquet is written by `write_parquet` with default compression,
`journal_lines` partitioned by `period`. "Parquet columns" reads only the columns
the view uses, in every period. "Parquet one period" also reads one period folder
of `journal_lines` (the last month in the data). The `period` column is in the
folder name, so it costs no bytes. Seed 42.

### small, 12 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 176986 | 35042 | 3650 | 48.5x |
| fct_trial_balance_monthly | 176986 | 14372 | 1878 | 94.2x |
| rpt_income_statement_monthly | 176986 | 13997 | 1503 | 117.8x |
| rpt_balance_sheet_monthly | 176986 | 13997 | 1503 | 117.8x |
| rpt_ar_aging | 192428 | 4689 | 4689 | 41.0x |
| rpt_ap_aging | 213302 | 7264 | 7264 | 29.4x |

### small, 36 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 540496 | 106145 | 3530 | 153.1x |
| fct_trial_balance_monthly | 540496 | 42313 | 1836 | 294.4x |
| rpt_income_statement_monthly | 540496 | 41938 | 1461 | 369.9x |
| rpt_balance_sheet_monthly | 540496 | 41938 | 1461 | 369.9x |
| rpt_ar_aging | 589797 | 13630 | 13630 | 43.3x |
| rpt_ap_aging | 650594 | 20964 | 20964 | 31.0x |

### medium, 12 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 450716 | 74703 | 7544 | 59.7x |
| fct_trial_balance_monthly | 450716 | 31556 | 3536 | 127.5x |
| rpt_income_statement_monthly | 450716 | 31181 | 3161 | 142.6x |
| rpt_balance_sheet_monthly | 450716 | 31181 | 3161 | 142.6x |
| rpt_ar_aging | 498852 | 12276 | 12276 | 40.6x |
| rpt_ap_aging | 542978 | 17067 | 17067 | 31.8x |

### medium, 36 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 1387254 | 227268 | 6933 | 200.1x |
| fct_trial_balance_monthly | 1387254 | 95907 | 3353 | 413.7x |
| rpt_income_statement_monthly | 1387254 | 95532 | 2978 | 465.8x |
| rpt_balance_sheet_monthly | 1387254 | 95532 | 2978 | 465.8x |
| rpt_ar_aging | 1536541 | 37344 | 37344 | 41.1x |
| rpt_ap_aging | 1671981 | 53432 | 53432 | 31.3x |

### large, 12 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 1244638 | 189742 | 17427 | 71.4x |
| fct_trial_balance_monthly | 1244638 | 80181 | 7707 | 161.5x |
| rpt_income_statement_monthly | 1244638 | 79806 | 7332 | 169.8x |
| rpt_balance_sheet_monthly | 1244638 | 79806 | 7332 | 169.8x |
| rpt_ar_aging | 1388407 | 31637 | 31637 | 43.9x |
| rpt_ap_aging | 1499157 | 43504 | 43504 | 34.5x |

### large, 36 months

| View | CSV bytes | Parquet columns | Parquet one period | CSV / one period |
| --- | ---: | ---: | ---: | ---: |
| dim_account | 478 | 707 | 707 | 0.7x |
| fct_gl_line | 3848524 | 580748 | 16770 | 229.5x |
| fct_trial_balance_monthly | 3848524 | 245720 | 7517 | 512.0x |
| rpt_income_statement_monthly | 3848524 | 245345 | 7142 | 538.9x |
| rpt_balance_sheet_monthly | 3848524 | 245345 | 7142 | 538.9x |
| rpt_ar_aging | 4294509 | 100269 | 100269 | 42.8x |
| rpt_ap_aging | 4635763 | 137373 | 137373 | 33.7x |

## Quality checks, streaming against pandas

The pandas baseline compares time and memory only. It is not the AWS
cost driver. Results are asserted equal before any number is written, on the data
and on a copy with planted errors. Time is the median of 5 runs. Memory is
the tracemalloc peak of one run, in bytes. pandas reads every column as Python
text (dtype object) so that tracemalloc sees it, and holds all tables at once.
The stream keeps only the key sets and entry totals. tracemalloc may not see
every buffer of the pandas C parser, so the pandas peak could be understated.
The record below was made before the `date_parse` and `line_one_sided` checks were added,
which add work to both methods.

| Size | Months | Stream s | Pandas s | Stream peak | Pandas peak |
| --- | ---: | ---: | ---: | ---: | ---: |
| small | 12 | 0.010 | 0.023 | 535240 | 994142 |
| small | 36 | 0.026 | 0.038 | 1148529 | 2423588 |
| medium | 12 | 0.031 | 0.053 | 1085071 | 2058523 |
| medium | 36 | 0.101 | 0.095 | 3800454 | 5931938 |
| large | 12 | 0.079 | 0.090 | 3506862 | 5303348 |
| large | 36 | 0.305 | 0.215 | 8350064 | 16466951 |

## Commands

```
make setup
python benchmarks/run.py --write docs/benchmark.md
python benchmarks/run.py --quick
python scripts/reproduce_readme.py --check
```
