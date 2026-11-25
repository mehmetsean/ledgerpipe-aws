import re

from asl_helpers import ROOT

DIRECT = {
    "lint": ("ruff check .", "ruff format --check ."),
    "types": ("mypy --strict src demo",),
    "test": ("pytest",),
}


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def make_runs(workflow, job):
    block = workflow.split(f"\n  {job}:\n", 1)[1].split("\n\n", 1)[0]
    runs = re.findall(r"- run: (make [^\n]+)", block)
    return {word for run in runs for word in run.split()[1:]}


def all_targets():
    line = re.search(r"^all: (.+)$", read("Makefile"), re.M)
    assert line is not None
    return line.group(1).split()


def test_all_has_targets_and_the_direct_ones_are_known():
    assert set(DIRECT) <= set(all_targets())
    assert len(all_targets()) > len(DIRECT)


def test_every_make_all_target_runs_in_a_ci_job():
    workflow = read(".github/workflows/ci.yml")
    covered = make_runs(workflow, "test") | make_runs(workflow, "terraform")
    for target in all_targets():
        if target in DIRECT:
            for command in DIRECT[target]:
                assert f"- run: {command}\n" in workflow
        else:
            assert target in covered, target


def test_guard_check_runs_in_the_terraform_job():
    workflow = read(".github/workflows/ci.yml")
    assert "tf-guard-check" in make_runs(workflow, "terraform")
    assert "tf-guard-check" not in make_runs(workflow, "test")
