# ADR 2: CSV in landing, Parquet from silver

Status: accepted.

Context: the quality check runs in Lambda. Reading Parquet there needs a large library.

Decision: landing holds CSV, checked with the standard library `csv` module. Parquet starts at silver, written by the transform job.

Consequence: the Lambda package has no third-party code.
