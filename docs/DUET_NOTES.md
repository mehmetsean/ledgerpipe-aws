# Duet notes

Short notes on decisions made during unattended review work, one line each.

- 2026-12-09: synthbiz could not be downloaded on the review machine, so the checks there used a local install of the same pinned commit (e60de623).
- 2026-12-09: terraform, tflint and checkov were not installed on the review machine, so the terraform job targets were checked only through CI on the pull requests.
- 2026-12-09: `make airflow-check` was not run: it downloads Apache Airflow and is not part of `make all` or CI.
- 2026-12-09: No Dependabot config was added. ledgerpipe-azure has one, but adding it here opens pull requests on its own, which is the owner's call.
- 2026-12-09: The repo turned public on Dec 6, so CI now runs on GitHub hosted runners. Pull request 23 pins the uv version for that path and its CI run passed.
