import os
import shutil
import signal
import subprocess
import sys
import time
from types import FrameType
from typing import Optional

GRACE = 5.0
POLL = 0.2
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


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
    assert pgid > 1 and pgid != os.getpgrp()
    if not group_alive(pgid):
        return
    signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while group_alive(pgid) and time.monotonic() < deadline:
        time.sleep(POLL)
    if group_alive(pgid):
        signal_group(pgid, signal.SIGKILL)


def watch(guard_pid: int, pgid: int) -> None:
    while os.getppid() == guard_pid:
        time.sleep(POLL)
    stop_group(pgid, GRACE)


def caught_signals() -> list[int]:
    return [s for s in SIGNALS if signal.getsignal(s) != signal.SIG_IGN]


def start_watcher(tf_pid: int, caught: list[int]) -> None:
    guard_pid = os.getpid()
    if os.fork() != 0:
        return
    try:
        for signum in caught:
            signal.signal(signum, signal.SIG_DFL)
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
    if shutil.which(name) is None:
        print("tf_guard: could not start the terraform command", file=sys.stderr)
        return 127
    waiting: list[int] = []
    box: list[subprocess.Popen[bytes]] = []

    def forward(signum: int, frame: Optional[FrameType]) -> None:
        if box:
            box[0].send_signal(signum)
        else:
            waiting.append(signum)

    caught = caught_signals()
    for signum in caught:
        signal.signal(signum, forward)
    read_end, write_end = os.pipe()
    gate = f'read go <&{read_end} || exit 1; exec {read_end}<&-; exec "$@"'
    child = subprocess.Popen(
        ["/bin/sh", "-c", gate, "sh", name, *argv],
        start_new_session=True,
        pass_fds=(read_end,),
    )
    box.append(child)
    os.close(read_end)
    start_watcher(child.pid, caught)
    try:
        os.write(write_end, b"go\n")
    except BrokenPipeError:
        pass
    os.close(write_end)
    while waiting:
        child.send_signal(waiting.pop(0))
    code = child.wait()
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
