# Third-party notices

This list names direct dev dependencies only. Packages they pull in keep their own licenses.

- pytest: MIT
- pytest-cov: MIT
- ruff: MIT
- mypy: MIT
- hypothesis: MPL-2.0 (dev dependency, used by the property tests)
- moto: Apache-2.0 (dev dependency, fakes S3 in the checksum tests)
- boto3: Apache-2.0 (dev dependency, the S3 client the checksum tests call; botocore comes with it under the same license)
- pyarrow: Apache-2.0 (dev dependency, writes and reads the Parquet files in the transform tests)
- duckdb: MIT (dev dependency, runs the gold view SQL in the tests; the name comes from the package classifier, not the license field)
- sqlglot: MIT (dev dependency, parses the gold view SQL in the tests)

The `glue39` dependency group (Python 3.9 check only) pins every package it installs. License names are read from installed metadata with `.venv39/bin/python -c "from importlib.metadata import metadata; print(metadata('attrs')['License-Expression'])"` after `make glue39`; some packages carry the name only in a classifier.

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

Check the license names: `.venv/bin/python scripts/list_licenses.py`.

hatchling is the build backend and is not installed in the check environment. Its license is MIT. Check: `gh api repos/pypa/hatch/license --jq .license.spdx_id`.

synthbiz, pinned to commit e60de62 (own repo, all rights reserved), is a dev dependency that generates the input data.
