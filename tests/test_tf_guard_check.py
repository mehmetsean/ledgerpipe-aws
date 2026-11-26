import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

from asl_helpers import ROOT
from conftest import exact

CHECK = ROOT / "scripts" / "tf_guard_check.py"
WAIT = 20.0

STAND_IN_GUARD = """import os
import subprocess
import sys
import time

subprocess.Popen(
    ["/bin/sh", sys.argv[1]], start_new_session=True, stdout=subprocess.DEVNULL
)
open(sys.argv[2], "w").close()
time.sleep(300)
"""

PROVIDER = "sleep 300\n"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("tf_guard_check", CHECK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def provider_pids() -> list[int]:
    out = subprocess.run(
        ["pgrep", "-f", "terraform-provider-stand-in"],
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=False,
    ).stdout
    return [int(part) for part in out.split()]


def wait_no_providers() -> bool:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if not provider_pids():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def stand_in(tmp_path: Path):
    guard = tmp_path / "guard.py"
    guard.write_text(STAND_IN_GUARD, encoding="utf-8")
    provider = tmp_path / "terraform-provider-stand-in.sh"
    provider.write_text(PROVIDER, encoding="utf-8")
    command = [sys.executable, str(guard), str(provider), str(tmp_path / "started")]
    yield command
    for pid in provider_pids():
        os.kill(pid, signal.SIGKILL)


def test_command_uses_absolute_paths_from_the_script_location() -> None:
    module = load()
    command = module.real_command()
    assert command[1] == str(ROOT / "scripts" / "tf_guard.py")
    assert command[2] == f"-chdir={ROOT / 'infra'}"
    assert command[3] == "test"
    assert module.ROOT == ROOT


def test_main_can_run_from_another_folder(tmp_path: Path) -> None:
    code = f"import runpy; print(runpy.run_path({str(CHECK)!r})['real_command']())"
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=True,
    )
    assert str(ROOT / "infra") in done.stdout


def test_left_over_group_is_stopped_and_reported(
    stand_in, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load()
    real = subprocess.Popen
    guards: list[subprocess.Popen[bytes]] = []

    def spy(*args, **kwargs):
        made = real(*args, **kwargs)
        if args and args[0] == stand_in:
            guards.append(made)
        return made

    monkeypatch.setattr(module.subprocess, "Popen", spy)
    code = module.main(stand_in, wait=WAIT, settle=0.5)
    assert code == 1
    assert len(guards) == 1
    assert guards[0].returncode == -signal.SIGKILL
    assert capsys.readouterr().err == (
        "tf_guard_check: processes of the group are left\n"
    )
    assert wait_no_providers()


def test_no_provider_seen_stops_the_guard(tmp_path: Path, capsys) -> None:
    pid_file = tmp_path / "pid"
    script = tmp_path / "idle.py"
    script.write_text(
        "import os, time\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    code = load().main([sys.executable, str(script)], wait=5.0, settle=0.5)
    assert code == 1
    assert capsys.readouterr().err == "tf_guard_check: no provider process was seen\n"
    pid = int(pid_file.read_text(encoding="utf-8"))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_error_in_the_check_still_stops_guard_and_group(
    stand_in, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load()
    real = module.pgrep
    calls: list[tuple[str, ...]] = []

    def broken(*args: str) -> list[int]:
        calls.append(args)
        if args[0] == "-g" and len(args) == 2:
            raise RuntimeError("pgrep failed")
        return real(*args)

    monkeypatch.setattr(module, "pgrep", broken)
    with pytest.raises(RuntimeError, match=exact("pgrep failed")):
        module.main(stand_in, wait=WAIT, settle=0.5)
    assert calls
    assert wait_no_providers()
