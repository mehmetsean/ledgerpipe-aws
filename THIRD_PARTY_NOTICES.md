# Third-party notices

This list names direct dev dependencies only. Packages they pull in keep their own licenses.

- pytest: MIT
- pytest-cov: MIT
- ruff: MIT
- mypy: MIT
- hypothesis: MPL-2.0 (dev dependency, used by the property tests)
- moto: Apache-2.0 (dev dependency, fakes S3 in the checksum tests)
- boto3: Apache-2.0 (dev dependency, the S3 client the checksum tests call; botocore comes with it under the same license)

The `glue39` dependency group (Python 3.9 check only) holds two more pins: pytest 8.4.2 (MIT) and hypothesis 6.141.1 (MPL-2.0).

Check the license names: `.venv/bin/python scripts/list_licenses.py`.

hatchling is the build backend and is not installed in the check environment. Its license is MIT. Check: `gh api repos/pypa/hatch/license --jq .license.spdx_id`.

synthbiz, pinned to commit e60de62 (own repo, all rights reserved), is a dev dependency that generates the input data.
