# Design

Status: early build. This file describes the planned design. The full behavior is in [spec.md](spec.md).

## Problem

A reader who wants a tested, least privilege AWS layout for ledger data, with accounting checks before load and a cost estimate per run, has to build it from scratch. ledgerpipe-aws is planned to be one example that can be checked without an AWS account.

## Constraints

- No AWS account, no cloud spend, no paid tool.
- Lambda code is planned to use the standard library only.
- Every claim has a check a reader can run.

## Planned module boundaries

- `ledgerpipe.schema`: table and column specs copied from synthbiz. Exists today.
- `ledgerpipe.landing`, `manifest`, `quality`: read the landed CSV, check the batch, run accounting checks.
- `ledgerpipe.transform`, `glue_job`: cast rows and write Parquet.
- `ledgerpipe.handlers`: the three Lambda functions.
- `ledgerpipe.asl`: load and walk the state machine definition.
- `ledgerpipe.cost`: itemized cost estimate from a dated price file.

## Options and choice

See "Design and trade-offs" in [spec.md](spec.md) and the decision records in [adr](adr).
