# ADR 1: Step Functions as the orchestrator

Status: accepted.

Context: the pipeline needs an orchestrator. Managed Airflow on AWS bills for its environment while it exists (https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/), and local Airflow is a larger install for a check that runs on every change.

Decision: Step Functions, defined in Terraform and started by EventBridge. The definition is JSON, so a test is planned to walk it with no AWS call.

Consequence: one Airflow DAG file, not deployed, is planned to call the same Python functions, with a text mapping from each state to a DAG task in docs.
