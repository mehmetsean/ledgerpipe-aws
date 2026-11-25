# ADR 5: A local demo with stand-ins

Status: accepted.

Context: the repo has no AWS account, so a reader needs another way to see one batch go through every step.

Options:

- LocalStack. Its Glue and Athena support needs a paid plan (https://docs.localstack.cloud/aws/licensing/, read 2026-11-24), and the repo has no paid tool.
- Run the state machine file in moto Step Functions. The demo would need Lambda, Glue and Athena behind it, and the demo has no stand-in for those services.
- Call the same Python functions the Lambda functions and the Glue job use, in the order that `asl.walk` gives for the real state machine file, with moto for S3, an in-memory stand-in for the Glue catalog and DuckDB for the gold views (chosen).

Decision: `demo/flow.py` walks the state machine file and runs a stand-in for each Task state. The result is one static HTML page from `demo/report.py`.

Consequence: the payload wiring of the state machine file is not exercised, and the cost usage numbers are local timings and calls to moto S3. The Limits section of the README says so. `tests/test_demo_flow.py` checks that every Task state of the file has a stand-in, and `make demo` and `make demo-rejected` fail when a run does not end as expected.
