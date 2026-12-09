# Contributing

This repo is all rights reserved (see LICENSE). Outside code contributions are not accepted. Bug
reports by issue are fine. Report security problems as SECURITY.md says, not with private details
in a public issue.

## Reporting a bug

Use the bug report form under Issues. Give the command you ran, what you expected and what
happened. Use synthetic data only. Do not paste real company data, keys or account ids.

## Checks before a pull request

Every pull request should pass `make all` from the repo root after `make setup`. It needs uv,
make, terraform 1.7 or newer, and tflint and checkov at the versions in `tools.pins` (README
section "Check the checks"). CI runs the same steps in a test job and a terraform job.

One change per pull request, with a line in CHANGELOG.md when it changes behavior. Never run
terraform apply or plan against an account from this repo.
