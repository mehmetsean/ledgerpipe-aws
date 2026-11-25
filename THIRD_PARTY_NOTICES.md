# Third-party notices

This list names direct dev dependencies and, where noted, the packages that moto's stepfunctions extra pulls in. Other packages they pull in keep their own licenses.

- pytest: MIT
- pytest-cov: MIT
- ruff: MIT
- mypy: MIT
- hypothesis: MPL-2.0 (dev dependency, used by the property tests)
- moto: Apache-2.0 (dev dependency, fakes S3 and Step Functions in the checksum and handler tests and in the local demo; installed with the s3 and stepfunctions extras)
- antlr4-python3-runtime: BSD (pulled in by moto's stepfunctions extra; the package metadata License field says BSD with no variant named)
- jsonpath-ng: Apache-2.0 (pulled in by moto's stepfunctions extra)
- boto3: Apache-2.0 (dev dependency, the S3 client the checksum tests call; botocore comes with it under the same license)
- pyarrow: Apache-2.0 (dev dependency, writes and reads the Parquet files in the transform tests)
- duckdb: MIT (dev dependency, runs the gold view SQL in the tests and in the local demo; the name comes from the package classifier, not the license field)
- sqlglot: MIT (dev dependency, parses the gold view SQL in the tests)
- pandas: BSD-3-Clause (dev dependency, the baseline in `benchmarks/pandas_baseline.py`; it pulls in numpy 2.5.5, whose metadata says BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0, and python-dateutil, which keeps its own license)

The `glue39` dependency group (Python 3.9 check only) pins every package it installs. Check: run `make glue39`, then `.venv39/bin/python scripts/list_licenses.py glue39`, which prints the license expression, the license field and the license classifiers of each package.

- pytest 8.4.2: MIT
- hypothesis 6.141.1: MPL-2.0
- attrs 26.1.0: MIT
- exceptiongroup 1.3.2: MIT (classifier)
- iniconfig 2.1.0: MIT
- packaging 26.3: Apache-2.0 OR BSD-2-Clause
- pluggy 1.6.0: MIT
- pygments 2.21.0: BSD-2-Clause
- sortedcontainers 2.4.0: Apache-2.0 (metadata says Apache 2.0)
- tomli 2.5.0: MIT
- typing-extensions 4.16.0: PSF-2.0

The `airflow` dependency group (only the offline DAG check, `make airflow-check`, not part of `dev`) pins three packages: apache-airflow 3.4.0, pytest 9.2.0 (MIT) and boto3 1.43.117 (Apache-2.0). The boto3 pin is the version in the Airflow constraints file, so that the install resolves. The Makefile passes that constraints file to the installer. The file is fetched by tag (`constraints-3.4.0/constraints-3.12.txt`) from the Apache Airflow project on GitHub, and is not copied into this repo. The URL answered HTTP 200 on 2026-11-25. Airflow installs many more packages with their own licenses. They are installed only into the virtual environment of the check, they are pinned by the constraints file and not by this repo, they are not listed here, and this repo does not redistribute them. Check: run `make airflow-check`, then run `scripts/list_licenses.py airflow` with the Python of the environment it made. It prints the license expression of each pinned package.

- apache-airflow 3.4.0: Apache-2.0 (also read from installed metadata: apache-airflow-providers-standard 1.21.0 and apache-airflow-task-sdk 1.4.0, both Apache-2.0, installed with it)

Check the license names: `.venv/bin/python scripts/list_licenses.py`.

hatchling is the build backend and is not installed in the check environment. Its license is MIT. Check: `gh api repos/pypa/hatch/license --jq .license.spdx_id`.

synthbiz, pinned to commit e60de62 (own repo, all rights reserved), is a dev dependency that generates the input data for the tests, the benchmark and the local demo.

## Terraform providers

The Terraform under `infra/` uses two providers, pinned by `infra/.terraform.lock.hcl`: hashicorp/aws 6.74.0 and hashicorp/archive 2.8.1. Both are under the Mozilla Public License 2.0. They are downloaded by `terraform init` and are not part of this repository. Check: after `make tf-init`, run `head -3 infra/.terraform/providers/registry.terraform.io/hashicorp/archive/*/*/LICENSE.txt` (or the same path with `aws`).
