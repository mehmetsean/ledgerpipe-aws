import importlib.util
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from asl_helpers import ROOT

GUARD = ROOT / "scripts" / "tf_guard.py"
WAIT = 20.0
WATCHED = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

STAND_IN = """#!/bin/sh
if [ "$1" = "exit" ]; then
  echo "$@" > "$TF_FAKE_ARGS"
  exit "$2"
fi
if [ "$1" = "stdin" ]; then
  read line
  echo "$line" > "$TF_FAKE_ARGS"
  exit 0
fi
if [ "$1" = "stubborn" ]; then
  trap "" TERM
fi
trap "exit 42" INT
if [ "$1" = "away" ]; then
  "$TF_FAKE_PYTHON" "$TF_FAKE_AWAY" &
else
  sleep 300 &
fi
echo "$$ $!" > "$TF_FAKE_PIDS.tmp"
mv "$TF_FAKE_PIDS.tmp" "$TF_FAKE_PIDS"
wait
"""

AWAY = """import os
import time

os.setsid()
open(os.environ["TF_FAKE_MOVED"], "w").close()
time.sleep(300)
"""


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("tf_guard", GUARD)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def alive(pid: int) -> bool:
    out = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=False,
    ).stdout.strip()
    return out != "" and not out.startswith("Z")


def wait_gone(pids: list[int]) -> bool:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if not any(alive(pid) for pid in pids):
            return True
        time.sleep(0.05)
    return False


def wait_group_gone(module: ModuleType, pgid: int) -> bool:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if not module.group_alive(pgid):
            return True
        time.sleep(0.05)
    return False


def write_whole(path: Path, text: str) -> None:
    draft = path.with_suffix(".tmp")
    draft.write_text(text, encoding="utf-8")
    draft.replace(path)


def default_signals() -> None:
    for signum in WATCHED:
        signal.signal(signum, signal.SIG_DFL)


class Run:
    def __init__(self, folder: Path) -> None:
        self.script = folder / "terraform"
        self.script.write_text(STAND_IN, encoding="utf-8")
        self.script.chmod(0o755)
        self.pid_file = folder / "pids"
        self.args_file = folder / "args"
        self.env = dict(os.environ)
        self.env["TF_GUARD_BIN"] = str(self.script)
        self.env["TF_FAKE_PIDS"] = str(self.pid_file)
        self.env["TF_FAKE_ARGS"] = str(self.args_file)
        self.moved = folder / "moved"
        away = folder / "away.py"
        away.write_text(AWAY, encoding="utf-8")
        self.env["TF_FAKE_PYTHON"] = sys.executable
        self.env["TF_FAKE_AWAY"] = str(away)
        self.env["TF_FAKE_MOVED"] = str(self.moved)
        self.started: list[subprocess.Popen[bytes]] = []

    def start(self, *args: str, ignored: str = "") -> subprocess.Popen[bytes]:
        command = [sys.executable, str(GUARD), *args]
        if ignored:
            trap = f'trap "" {ignored}; exec "$@"'
            command = ["/bin/sh", "-c", trap, "sh", *command]
        guard = subprocess.Popen(
            command,
            env=self.env,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=default_signals,
        )
        self.started.append(guard)
        return guard

    def pids(self) -> list[int]:
        deadline = time.monotonic() + WAIT
        while not self.pid_file.exists():
            assert time.monotonic() < deadline, "stand-in did not start"
            time.sleep(0.05)
        found = [int(part) for part in self.pid_file.read_text("utf-8").split()]
        assert len(found) == 2
        assert all(alive(pid) for pid in found)
        return found

    def cleanup(self) -> None:
        if self.pid_file.exists():
            for part in self.pid_file.read_text("utf-8").split():
                if alive(int(part)):
                    os.kill(int(part), signal.SIGKILL)
        for guard in self.started:
            if guard.poll() is None:
                guard.kill()
            guard.wait(timeout=WAIT)


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Run]:
    item = Run(tmp_path)
    yield item
    item.cleanup()


@pytest.mark.parametrize("code", [0, 3])
def test_exit_code_and_arguments_pass_through(run: Run, code: int) -> None:
    guard = run.start("exit", str(code), "-chdir=infra")
    assert guard.wait(timeout=WAIT) == code
    expected = f"exit {code} -chdir=infra\n"
    assert run.args_file.read_text(encoding="utf-8") == expected


def test_killed_stand_in_leaves_no_child(run: Run) -> None:
    guard = run.start("hang")
    stand_in, child = run.pids()
    os.kill(stand_in, signal.SIGKILL)
    assert guard.wait(timeout=WAIT) == 128 + signal.SIGKILL
    assert wait_gone([stand_in, child])


def test_killed_guard_leaves_nothing(run: Run) -> None:
    guard = run.start("hang")
    stand_in, child = run.pids()
    guard.kill()
    assert guard.wait(timeout=WAIT) == -signal.SIGKILL
    assert wait_gone([stand_in, child])


@pytest.mark.parametrize(
    ("signum", "code"),
    [
        (signal.SIGTERM, 128 + signal.SIGTERM),
        (signal.SIGINT, 42),
        (signal.SIGHUP, 128 + signal.SIGHUP),
    ],
)
def test_signal_is_forwarded_and_nothing_is_left(
    run: Run, signum: int, code: int
) -> None:
    guard = run.start("hang")
    stand_in, child = run.pids()
    guard.send_signal(signum)
    assert guard.wait(timeout=WAIT) == code
    assert wait_gone([stand_in, child])


def test_killed_guard_with_stubborn_group_ends_in_kill(run: Run) -> None:
    guard = run.start("stubborn")
    stand_in, child = run.pids()
    guard.kill()
    guard.wait(timeout=WAIT)
    assert wait_gone([stand_in, child])


def test_child_that_left_the_group_is_not_stopped(run: Run) -> None:
    module = load()
    guard = run.start("away")
    stand_in, child = run.pids()
    deadline = time.monotonic() + WAIT
    while not run.moved.exists():
        assert time.monotonic() < deadline, "child did not move"
        time.sleep(0.05)
    guard.kill()
    guard.wait(timeout=WAIT)
    assert wait_gone([stand_in])
    assert wait_group_gone(module, stand_in)
    assert alive(child)


def test_stand_in_reads_stdin_without_a_terminal(run: Run) -> None:
    guard = subprocess.Popen(
        [sys.executable, str(GUARD), "stdin"],
        env=run.env,
        stdin=subprocess.PIPE,
        preexec_fn=default_signals,
    )
    run.started.append(guard)
    assert guard.stdin is not None
    guard.stdin.write(b"hello\n")
    guard.stdin.close()
    assert guard.wait(timeout=WAIT) == 0
    assert run.args_file.read_text(encoding="utf-8") == "hello\n"


@pytest.mark.parametrize("delay", [0.0, 0.01, 0.03, 0.06, 0.1, 0.2])
def test_guard_killed_right_after_start_leaves_nothing(run: Run, delay: float) -> None:
    guard = run.start("hang")
    time.sleep(delay)
    guard.kill()
    guard.wait(timeout=WAIT)
    time.sleep(1.0)
    found = []
    if run.pid_file.exists():
        found = [int(part) for part in run.pid_file.read_text("utf-8").split()]
    assert wait_gone(found)


def test_stop_group_waits_then_kills() -> None:
    module = load()
    code = 'trap "" TERM; echo ready; sleep 300 & wait'
    shell = subprocess.Popen(
        ["/bin/sh", "-c", code],
        stdout=subprocess.PIPE,
        start_new_session=True,
        preexec_fn=default_signals,
    )
    try:
        assert shell.stdout is not None
        assert shell.stdout.readline() == b"ready\n"
        started = time.monotonic()
        module.stop_group(shell.pid, 0.5)
        assert time.monotonic() - started >= 0.5
        assert shell.wait(timeout=WAIT) == -signal.SIGKILL
        assert wait_group_gone(module, shell.pid)
    finally:
        if shell.poll() is None:
            shell.kill()
            shell.wait(timeout=WAIT)
        assert shell.stdout is not None
        shell.stdout.close()


def test_stop_group_returns_early_when_group_obeys() -> None:
    module = load()
    shell = subprocess.Popen(
        ["/bin/sh", "-c", "sleep 300"],
        start_new_session=True,
        preexec_fn=default_signals,
    )
    reaper = threading.Thread(target=shell.wait)
    reaper.start()
    try:
        started = time.monotonic()
        module.stop_group(shell.pid, WAIT)
        assert time.monotonic() - started < WAIT / 2
        reaper.join(timeout=WAIT)
        assert shell.returncode == -signal.SIGTERM
    finally:
        if shell.poll() is None:
            shell.kill()
        reaper.join(timeout=WAIT)


def test_stop_group_refuses_unsafe_groups() -> None:
    module = load()
    for pgid in (0, 1, os.getpgrp()):
        with pytest.raises(AssertionError):
            module.stop_group(pgid, 0.1)


def test_stop_group_on_a_missing_group_is_quiet() -> None:
    module = load()
    shell = subprocess.Popen(["/bin/sh", "-c", "exit 0"], start_new_session=True)
    shell.wait(timeout=WAIT)
    module.stop_group(shell.pid, 0.1)
    assert not module.group_alive(shell.pid)


def test_missing_binary_is_a_clean_error(run: Run) -> None:
    run.env["TF_GUARD_BIN"] = str(run.script) + "-missing"
    guard = subprocess.run(
        [sys.executable, str(GUARD), "exit", "0"],
        env=run.env,
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=False,
    )
    assert guard.returncode == 127
    assert guard.stderr == "tf_guard: could not start the terraform command\n"


def test_makefile_runs_provider_targets_through_the_guard() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "TF = python3 scripts/tf_guard.py -chdir=infra\n" in makefile
    for target in ["init -backend=false -input=false", "validate", "test"]:
        assert f"\t$(TF) {target}\n" in makefile


@pytest.mark.parametrize("name", ["README.md", "docs/spec.md"])
def test_docs_state_the_grace_written_in_the_code(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    match = re.search(r"up to (\d+) seconds later, SIGKILL", text)
    assert match is not None
    assert float(match.group(1)) == load().GRACE


DRIVER = """import os
import signal
import subprocess
import sys

sys.path.insert(0, os.environ["TF_FAKE_SCRIPTS"])
import tf_guard

mode = sys.argv[1]
real_popen = subprocess.Popen


def early_signal(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGTERM)
    return real_popen(*args, **kwargs)


def broken_write(fd, data):
    raise BrokenPipeError

if mode == "early":
    subprocess.Popen = early_signal
if mode == "broken":
    os.write = broken_write
sys.exit(tf_guard.main(sys.argv[2:]))
"""


def drive(run: Run, mode: str, *args: str) -> subprocess.CompletedProcess[str]:
    driver = run.script.parent / "driver.py"
    driver.write_text(DRIVER, encoding="utf-8")
    run.env["TF_FAKE_SCRIPTS"] = str(GUARD.parent)
    return subprocess.run(
        [sys.executable, str(driver), mode, *args],
        env=run.env,
        stdin=subprocess.DEVNULL,
        preexec_fn=default_signals,
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=False,
    )


def test_signal_before_the_child_exists_is_forwarded_later(run: Run) -> None:
    done = drive(run, "early", "hang")
    assert done.returncode == 128 + signal.SIGTERM
    assert done.stderr == ""


def test_broken_pipe_to_the_gate_is_not_a_traceback(run: Run) -> None:
    done = drive(run, "broken", "exit", "0")
    assert done.returncode == 1
    assert done.stderr == ""
    assert not run.args_file.exists()


def test_watcher_resets_signal_handlers(tmp_path: Path, monkeypatch) -> None:
    module = load()
    seen = tmp_path / "seen"

    def fake_watch(guard_pid: int, pgid: int) -> None:
        names = [signal.getsignal(s) == signal.SIG_DFL for s in WATCHED]
        write_whole(seen, repr(names))

    monkeypatch.setattr(module, "watch", fake_watch)
    old = [signal.signal(s, lambda *a: None) for s in WATCHED]
    try:
        module.start_watcher(os.getpid(), list(WATCHED))
        deadline = time.monotonic() + WAIT
        while not seen.exists():
            assert time.monotonic() < deadline, "watcher did not run"
            time.sleep(0.05)
    finally:
        for s, handler in zip(WATCHED, old):
            signal.signal(s, handler)
    assert seen.read_text(encoding="utf-8") == "[True, True, True]"


def test_watcher_keeps_an_ignored_signal_ignored(tmp_path: Path, monkeypatch) -> None:
    module = load()
    seen = tmp_path / "seen"

    def fake_watch(guard_pid: int, pgid: int) -> None:
        found = signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
        write_whole(seen, repr(found))

    monkeypatch.setattr(module, "watch", fake_watch)
    old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        module.start_watcher(os.getpid(), module.caught_signals())
        deadline = time.monotonic() + WAIT
        while not seen.exists():
            assert time.monotonic() < deadline, "watcher did not run"
            time.sleep(0.05)
    finally:
        signal.signal(signal.SIGHUP, old)
    assert seen.read_text(encoding="utf-8") == "True"


@pytest.mark.parametrize(
    ("name", "signum"),
    [("HUP", signal.SIGHUP), ("INT", signal.SIGINT), ("TERM", signal.SIGTERM)],
)
def test_signal_ignored_by_the_caller_stays_ignored(
    run: Run, name: str, signum: int
) -> None:
    guard = run.start("hang", ignored=name)
    stand_in, child = run.pids()
    guard.send_signal(signum)
    os.kill(stand_in, signum)
    time.sleep(0.5)
    assert guard.poll() is None
    assert alive(stand_in) and alive(child)
    os.kill(child, signal.SIGKILL)
    os.kill(stand_in, signal.SIGKILL)
    assert guard.wait(timeout=WAIT) == 128 + signal.SIGKILL
    assert wait_gone([stand_in, child])
