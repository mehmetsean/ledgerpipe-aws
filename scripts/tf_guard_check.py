import os
import signal
import subprocess
import sys
import time

WAIT = 120.0


def pgrep(*args: str) -> list[int]:
    out = subprocess.run(
        ["pgrep", *args], capture_output=True, text=True, check=False
    ).stdout
    return [int(part) for part in out.split()]


def main() -> int:
    guard = subprocess.Popen(
        [sys.executable, "scripts/tf_guard.py", "-chdir=infra", "test"],
        start_new_session=True,
    )
    group = 0
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline and guard.poll() is None:
        children = pgrep("-P", str(guard.pid))
        if children and pgrep("-g", str(children[0]), "-f", "terraform-provider"):
            group = children[0]
            break
        time.sleep(0.1)
    if group == 0:
        guard.kill()
        guard.wait()
        print("tf_guard_check: no provider process was seen", file=sys.stderr)
        return 1
    os.kill(guard.pid, signal.SIGKILL)
    guard.wait()
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if not pgrep("-g", str(group)):
            print("tf_guard_check: ok, the group is gone")
            return 0
        time.sleep(0.2)
    print("tf_guard_check: processes of the group are left", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
