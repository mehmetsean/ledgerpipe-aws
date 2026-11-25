# Data

All data in this repo is synthetic. No data files are stored in the repo: test runs and the local demo generate them with synthbiz, and the demo reports under `demo/out/` are ignored by git.

Used: synthbiz (https://github.com/mehmetsean/synthbiz, tag v0.2.0, commit e60de623bba11135dac1794a8e883bcc9b02face). The synthbiz LICENSE file at that commit reads: Copyright (c) 2026 Mehmet Tuzunkan. All rights reserved. Check: `gh api "repos/mehmetsean/synthbiz/contents/LICENSE?ref=e60de623bba11135dac1794a8e883bcc9b02face" --jq .content | base64 -d | head -1`

Check the tag: `gh api repos/mehmetsean/synthbiz/git/refs/tags/v0.2.0 -q .object.sha` prints an annotated tag object, and `gh api repos/mehmetsean/synthbiz/git/tags/$(gh api repos/mehmetsean/synthbiz/git/refs/tags/v0.2.0 -q .object.sha) -q .object.sha` prints e60de623bba11135dac1794a8e883bcc9b02face.

Check the pin: `tests/test_scaffold.py` compares the commit in this file with pyproject.toml. By hand: `grep synthbiz pyproject.toml` shows the same commit hash.

No real ledger, bank or company data is used or stored. The run report pages written by `make demo` carry the same all rights reserved notice as the code, checked by `tests/test_demo_report.py`.
