import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
WAIT = 120.0
SETTLE = 30.0


def pgrep(*args: str) -> list[int]:
    out = subprocess.run(
        ["pgrep", *args], capture_output=True, text=True, check=False
    ).stdout
    return [int(part) for part in out.split()]


def real_command() -> list[str]:
    guard = ROOT / "scripts" / "tf_guard.py"
    return [sys.executable, str(guard), f"-chdir={ROOT / 'infra'}", "test"]


def find_group(guard: "subprocess.Popen[bytes]", wait: float) -> int:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and guard.poll() is None:
        children = pgrep("-P", str(guard.pid))
        if children and pgrep("-g", str(children[0]), "-f", "terraform-provider"):
            return children[0]
        time.sleep(0.1)
    return 0


def run(command: list[str], wait: float, settle: float) -> int:
    left: list[int] = []
    guard = subprocess.Popen(command, start_new_session=True)
    try:
        group = find_group(guard, wait)
        if group == 0:
            print("tf_guard_check: no provider process was seen", file=sys.stderr)
            return 1
        left.append(group)
        os.kill(guard.pid, signal.SIGKILL)
        guard.wait()
        end = time.monotonic() + settle
        while time.monotonic() < end:
            if not pgrep("-g", str(group)):
                left.clear()
                print("tf_guard_check: ok, the group is gone")
                return 0
            time.sleep(0.2)
        print("tf_guard_check: processes of the group are left", file=sys.stderr)
        return 1
    finally:
        if guard.poll() is None:
            guard.kill()
            guard.wait()
        for group in left:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGKILL)


def main(
    command: Optional[list[str]] = None, wait: float = WAIT, settle: float = SETTLE
) -> int:
    return run(command or real_command(), wait, settle)


if __name__ == "__main__":
    sys.exit(main())
