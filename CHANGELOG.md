# Changelog

## Unreleased

- Spec: ledgerlake aging bucket names, superseded tagging for every silver table, CI runner text. Pinned the whole `glue39` group.
- Python 3.9 check for the shared modules (`make glue39`), spec fixes for rollback, quarantine, gold views and checksums.
- Transform from CSV rows to Parquet (`cast_row`, `write_parquet`) and the seven gold view files in `sql/gold`, with DuckDB and sqlglot tests. pyarrow, duckdb and sqlglot are pinned dev dependencies.
- Seeded helper that plants quality errors into a batch, and an S3 SHA-256 checksum decoder.
- Landing CSV reader and batch manifest parser, with unit, property and real-output tests.
- Scaffold: pinned dev tools, license fields, schema copied from synthbiz, local check.
