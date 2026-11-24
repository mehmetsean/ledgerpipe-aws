# Third-party notices

- pytest: MIT
- pytest-cov: MIT
- ruff: MIT
- mypy: MIT
- hypothesis: MPL-2.0 (dev dependency, used by the property tests)

hatchling is the build backend and is not installed in the check environment. Its license is MIT. Check: `gh api repos/pypa/hatch/license --jq .license.spdx_id`.

synthbiz, pinned to commit e60de62 (own repo, all rights reserved), is a dev dependency that generates the input data.
