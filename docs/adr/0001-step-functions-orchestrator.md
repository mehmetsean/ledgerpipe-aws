# ADR 1: Step Functions as the orchestrator

Status: accepted.

Context: the pipeline needs an orchestrator. Managed Airflow on AWS bills for its environment while it exists (https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/), and local Airflow adds apache-airflow as a pinned dependency group.

Decision: Step Functions, defined in Terraform and started by EventBridge. The definition is JSON, so a test walks it with no AWS call (`tests/test_asl.py`).

Consequence: one Airflow DAG file, not deployed, calls Python functions from `src/ledgerpipe`, with a text mapping from each state to a DAG task in [docs/orchestration.md](../orchestration.md). Some of those functions only compute locations: the AWS calls for those steps are made by the handlers and the Glue job, which the DAG tasks do not call.
