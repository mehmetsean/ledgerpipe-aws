import os
import signal
import subprocess
import sys
import time
from types import FrameType
from typing import Optional

GRACE = 5.0
POLL = 0.2


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def signal_group(pgid: int, signum: int) -> None:
    try:
        os.killpg(pgid, signum)
    except (ProcessLookupError, PermissionError):
        pass


def stop_group(pgid: int, grace: float) -> None:
    signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while group_alive(pgid) and time.monotonic() < deadline:
        time.sleep(POLL)
    signal_group(pgid, signal.SIGKILL)


def watch(guard_pid: int, pgid: int) -> None:
    while os.getppid() == guard_pid:
        time.sleep(POLL)
    stop_group(pgid, GRACE)


def start_watcher(tf_pid: int) -> None:
    guard_pid = os.getpid()
    if os.fork() != 0:
        return
    try:
        os.setsid()
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        os.closerange(3, 4096)
        watch(guard_pid, tf_pid)
    finally:
        os._exit(0)


def main(argv: list[str]) -> int:
    name = os.environ.get("TF_GUARD_BIN") or "terraform"
    try:
        child = subprocess.Popen([name, *argv], start_new_session=True)
    except OSError:
        print("tf_guard: could not start the terraform command", file=sys.stderr)
        return 127
    start_watcher(child.pid)

    def forward(signum: int, frame: Optional[FrameType]) -> None:
        child.send_signal(signum)

    signal.signal(signal.SIGINT, forward)
    signal.signal(signal.SIGTERM, forward)
    code = child.wait()
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
