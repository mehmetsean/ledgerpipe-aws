import argparse
import contextlib
import os
import sys
import tempfile
from pathlib import Path

import flow
from report import render


class OutputError(ValueError):
    pass


def write_report(path: Path, text: str) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise OutputError(f"{ascii(str(path))} is not a regular file")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.chmod(name, 0o644)
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="run_local.py", allow_abbrev=False)
    parser.add_argument("--rejected", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as work:
        found = flow.run_batch(args.rejected, Path(work))
    try:
        write_report(args.out, render(found.report))
    except OutputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        reason = error.strerror or type(error).__name__
        print(f"error: cannot write {ascii(str(args.out))}: {reason}", file=sys.stderr)
        return 2
    status = found.report.status
    print(f"{status}: wrote {ascii(str(args.out))}")
    wanted = "rejected" if args.rejected else "succeeded"
    if status != wanted:
        print(f"error: the run ended as {status}, not {wanted}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
