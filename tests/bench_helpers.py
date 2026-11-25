import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for folder in ("benchmarks", "scripts"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

import bytes_scanned  # noqa: E402
import common  # noqa: E402
import pandas_baseline  # noqa: E402
import reproduce_readme  # noqa: E402
import run  # noqa: E402

__all__ = [
    "ROOT",
    "bytes_scanned",
    "common",
    "pandas_baseline",
    "reproduce_readme",
    "run",
]
