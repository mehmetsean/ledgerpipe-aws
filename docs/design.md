# Design

Status: early build. This file describes the planned design. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is planned to be one example that can be checked without an AWS account.

## Constraints

- No AWS account, no cloud spend, no paid tool.
- Lambda code is planned to use the standard library only.
- Every claim has a check a reader can run.

## Module boundaries

- `ledgerpipe.schema`: table and column specs copied from synthbiz. Exists today.
- `ledgerpipe.planting`: exists today. Plants a counted set of quality errors into a batch with a seed, because synthbiz output has none.
- `ledgerpipe.checksum`: exists today. Turns the S3 `ChecksumSHA256` value into hex and rejects composite values.
- `ledgerpipe.landing`, `manifest`: exist today. `landing` reads one landed CSV table and raises `LandingError` on a bad header, a bad row, bad UTF-8 or a csv error. `manifest` parses the synthbiz `manifest.json` file list and compares it with the files present.
- `ledgerpipe.quality`: exists today. Runs the accounting checks in one pass over the rows (memory grows with the number of distinct keys) and returns one result per check and table, with a severity. Only error-level failures block a batch.
- `ledgerpipe.transform`, `glue_job`: planned. Cast rows and write Parquet.
- `ledgerpipe.handlers`: planned. The three Lambda functions.
- `ledgerpipe.asl`: planned. Load and walk the state machine definition.
- `ledgerpipe.cost`: planned. Itemized cost estimate from a dated price file.

## Caller duties

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).
