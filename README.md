# ledgerpipe-aws

Status: early build. Built so far: the table schema copied from synthbiz, the landing CSV reader and the batch manifest parser, with unit and property tests, and a test that reads real synthbiz output. The quality checks, the pipeline, the Terraform and the handlers are not built yet. The planned design is in [docs/spec.md](docs/spec.md) and [docs/design.md](docs/design.md).

ledgerpipe-aws is planned to be a small, checkable AWS pipeline for synthetic ledger data: S3, Glue, Athena, Lambda, EventBridge and Step Functions, described in Terraform, with plain Python for the logic. Every claim is planned to have a check that runs on this machine with no AWS account.

This code has never run on a real AWS account. Nothing here has been deployed.

Not affiliated with Amazon Web Services.

## Check what exists today

1. Install: `make setup`
2. Run the checks: `make all`

The checks today run ruff, mypy in strict mode and pytest. They cover the schema, the landing reader, the manifest parser and the license fields. The property tests use hypothesis. The workflow in `.github/workflows/ci.yml` runs ruff, ruff format, mypy strict and pytest. The full check list in docs/spec.md is planned. The dev install pulls synthbiz from GitHub, so it needs network access.

## Usage notes

Callers open files with `encoding="utf-8", newline=""`. Size caps are the caller's job: the manifest text (about 1 MB) and the number of rows.

## Limits

- No deploy to a real account is planned.
- All data is synthetic. See [DATA.md](DATA.md).

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
