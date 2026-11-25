# ADR 2: CSV in landing, Parquet from silver

Status: accepted.

Context: the quality check runs in Lambda. Reading Parquet there needs a third-party Parquet reader.

Decision: landing holds CSV, checked with the standard library `csv` module. Parquet starts at silver, written by the transform job.

Consequence: the Lambda code needs no Parquet reader. The handlers import boto3 and botocore, which are AWS libraries and not a Parquet reader.
