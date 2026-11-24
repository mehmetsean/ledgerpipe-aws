# ADR 1: Step Functions as the orchestrator

Status: accepted.

Context: the pipeline needs an orchestrator. Airflow is named often in job postings. Managed Airflow on AWS has a standing monthly cost, and local Airflow is heavy for a check that runs on every change.

Decision: Step Functions, defined in Terraform and started by EventBridge. The definition is JSON, so a test can walk it with no AWS call.

Consequence: a text mapping of each state to an Airflow task is planned in docs, marked not built.
