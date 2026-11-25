import errno
import os
import runpy
import sys

import pytest

from conftest import exact
from demo_helpers import ROOT, flow, report, run_local, sample
from ledgerpipe import cost


def canned(status):
    usage = cost.RunUsage(0, 0, 0, 0, 1, [], 0, 0)

    def run_batch(rejected, work):
        assert work.is_dir()
        return flow.LocalRun(sample(status=status), usage, None, "0.100")

    return run_batch


def test_main_writes_the_rendered_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))
    out = tmp_path / "new" / "report.html"
    assert run_local.main(["--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == report.render(sample())
    assert capsys.readouterr().out == f"succeeded: wrote {str(out)!r}\n"
    assert os.listdir(out.parent) == ["report.html"]
    assert out.stat().st_mode & 0o777 == 0o644


def test_main_rejected_flag_expects_a_rejected_run(tmp_path, monkeypatch):
    monkeypatch.setattr(flow, "run_batch", canned("rejected"))
    assert run_local.main(["--rejected", "--out", str(tmp_path / "r.html")]) == 0


@pytest.mark.parametrize(
    "status, flags, message",
    [
        ("rejected", [], "error: the run ended as rejected, not succeeded\n"),
        ("failed", [], "error: the run ended as failed, not succeeded\n"),
        (
            "succeeded",
            ["--rejected"],
            "error: the run ended as succeeded, not rejected\n",
        ),
    ],
)
def test_main_fails_when_the_run_ends_another_way(
    tmp_path, monkeypatch, capsys, status, flags, message
):
    monkeypatch.setattr(flow, "run_batch", canned(status))
    out = tmp_path / "report.html"
    assert run_local.main([*flags, "--out", str(out)]) == 1
    assert capsys.readouterr().err == message
    assert out.is_file()


def test_main_needs_an_output_path(capsys):
    with pytest.raises(SystemExit, match=exact("2")) as stopped:
        run_local.main([])
    assert stopped.value.code == 2
    assert "the following arguments are required: --out" in capsys.readouterr().err


def test_main_work_folder_is_under_tmpdir_and_removed(tmp_path, monkeypatch):
    seen = []

    def run_batch(rejected, work):
        seen.append(work)
        return canned("succeeded")(rejected, work)

    monkeypatch.setattr(flow, "run_batch", run_batch)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(run_local.tempfile, "tempdir", None)
    out = tmp_path / "out" / "report.html"
    assert run_local.main(["--out", str(out)]) == 0
    assert seen[0].parent.resolve() == tmp_path.resolve()
    assert not seen[0].exists()
    monkeypatch.setattr(run_local.tempfile, "tempdir", None)


def test_write_replaces_an_old_report(tmp_path):
    out = tmp_path / "report.html"
    out.write_text("old", encoding="utf-8")
    run_local.write_report(out, "new")
    assert out.read_text(encoding="utf-8") == "new"
    assert os.listdir(tmp_path) == ["report.html"]


def test_failed_write_removes_its_temp_file(tmp_path, monkeypatch):
    out = tmp_path / "report.html"
    out.write_text("old", encoding="utf-8")

    def broken(source, target):
        raise OSError("move failed")

    monkeypatch.setattr(run_local.os, "replace", broken)
    with pytest.raises(OSError, match=exact("move failed")):
        run_local.write_report(out, "new")
    assert os.listdir(tmp_path) == ["report.html"]
    assert out.read_text(encoding="utf-8") == "old"


def test_interrupted_write_removes_its_temp_file(tmp_path, monkeypatch):
    def interrupted(source, mode):
        raise KeyboardInterrupt

    monkeypatch.setattr(run_local.os, "chmod", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_local.write_report(tmp_path / "report.html", "new")
    assert os.listdir(tmp_path) == []


def test_write_refuses_a_link_and_leaves_its_target(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "report.html"
    link.symlink_to(target)
    message = f"{str(link)!r} is not a regular file"
    with pytest.raises(run_local.OutputError, match=exact(message)):
        run_local.write_report(link, "new")
    assert target.read_text(encoding="utf-8") == "keep"
    assert link.is_symlink()


def test_write_refuses_a_dangling_link_and_a_folder(tmp_path):
    link = tmp_path / "report.html"
    link.symlink_to(tmp_path / "missing")
    folder = tmp_path / "folder"
    folder.mkdir()
    for path in (link, folder):
        message = f"{str(path)!r} is not a regular file"
        with pytest.raises(run_local.OutputError, match=exact(message)):
            run_local.write_report(path, "new")
    assert not (tmp_path / "missing").exists()
    assert os.listdir(folder) == []


def test_main_reports_a_refused_output_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))
    assert run_local.main(["--out", str(tmp_path)]) == 2
    assert (
        capsys.readouterr().err == f"error: {str(tmp_path)!r} is not a regular file\n"
    )


@pytest.mark.parametrize(
    "parts, code",
    [(("report.html",), errno.EEXIST), (("sub", "report.html"), errno.ENOTDIR)],
)
def test_main_reports_an_output_path_under_a_file(
    tmp_path, monkeypatch, capsys, parts, code
):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))
    blocker = tmp_path / "file.txt"
    blocker.write_text("keep", encoding="utf-8")
    out = blocker.joinpath(*parts)
    assert run_local.main(["--out", str(out)]) == 2
    captured = capsys.readouterr()
    reason = os.strerror(code)
    assert captured.err == f"error: cannot write {str(out)!r}: {reason}\n"
    assert captured.out == ""
    assert blocker.read_text(encoding="utf-8") == "keep"


def test_main_reports_an_error_without_a_reason(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))

    def broken(path, text):
        raise OSError

    monkeypatch.setattr(run_local, "write_report", broken)
    out = tmp_path / "report.html"
    assert run_local.main(["--out", str(out)]) == 2
    assert capsys.readouterr().err == f"error: cannot write {str(out)!r}: OSError\n"


def test_hidden_characters_in_the_path_are_printed_as_escapes(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))
    out = tmp_path / "a‮b.html"
    assert run_local.main(["--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "‮" not in printed
    assert "a\\u202eb.html" in printed


def test_script_entry_point(tmp_path, monkeypatch):
    monkeypatch.setattr(flow, "run_batch", canned("succeeded"))
    out = tmp_path / "report.html"
    monkeypatch.setattr(sys, "argv", ["run_local.py", "--out", str(out)])
    with pytest.raises(SystemExit, match=exact("0")) as stopped:
        runpy.run_path(str(ROOT / "demo" / "run_local.py"), run_name="__main__")
    assert stopped.value.code == 0
    assert out.is_file()
