import re

import pytest

from asl_helpers import ROOT

DIRECT = {
    "lint": ["ruff check .", "ruff format --check ."],
    "types": ["mypy --strict src demo"],
    "test": ["pytest -rs"],
}
JOBS = ("test", "terraform")
SETUP_IF = "${{ !github.event.repository.private }}"
STEP_KEY = re.compile(r"^ {6}(?:- | {2})([\w-]+):(.*)$")
JOB_KEY = re.compile(r"^ {4}([\w-]+):")
HIDES = re.compile(r"\|\||;\s*true\b|\bset\s+\+(?:\w*e|o\s+errexit)")
ALL_JOBS = (*JOBS, "ci")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def job_lines(workflow, job):
    lines = workflow.split("\n")
    start = lines.index(f"  {job}:") + 1
    found = []
    for line in lines[start:]:
        if line and not line.startswith("   "):
            break
        found.append(line)
    return found


def steps(lines):
    found = []
    for index, line in enumerate(lines):
        if line.startswith("      - "):
            found.append({})
        key = STEP_KEY.match(line)
        if found and key:
            value = key.group(2).strip()
            if value == "|":
                body = []
                for more in lines[index + 1 :]:
                    if not more.startswith("          "):
                        break
                    body.append(more.strip())
                value = "\n".join(body)
            found[-1][key.group(1)] = value
    return found


def problems(workflow, makefile):
    found = []
    runs = []
    for job in ALL_JOBS:
        for step in steps(job_lines(workflow, job)):
            for line in step.get("run", "").split("\n"):
                if HIDES.search(line):
                    found.append(f"job {job} hides a failure: {line}")
    for job in JOBS:
        lines = job_lines(workflow, job)
        for line in lines:
            key = JOB_KEY.match(line)
            if key and key.group(1) in ("if", "continue-on-error"):
                found.append(f"job {job} has {key.group(1)}")
        for step in steps(lines):
            for key in ("if", "continue-on-error"):
                if key not in step:
                    continue
                if key == "if" and "uses" in step and step["if"] == SETUP_IF:
                    continue
                found.append(f"job {job} has a step with {key}")
            if "run" in step:
                runs.extend(step["run"].split("\n"))
    targets = {w for r in runs if r.startswith("make ") for w in r.split()[1:]}
    for target in all_targets(makefile):
        if target not in DIRECT:
            if target not in targets:
                found.append(f"target {target} runs in no CI job")
            continue
        made = recipe(makefile, target)
        if made != DIRECT[target]:
            found.append(f"target {target} recipe is {made}")
        for command in made:
            if command not in runs:
                found.append(f"command {command} runs in no CI job")
    return found


def recipe(makefile, target):
    lines = makefile.split("\n")
    start = lines.index(f"{target}:") + 1
    commands = []
    for line in lines[start:]:
        if not line.startswith("\t"):
            break
        text = line[1:].removeprefix(". .venv/bin/activate && ")
        text = text.replace("$(BANNED_ENV) ", "")
        commands.extend(text.split(" && "))
    return commands


def all_targets(makefile):
    line = re.search(r"^all: (.+)$", makefile, re.M)
    assert line is not None
    return line.group(1).split()


def test_all_has_targets_and_the_direct_ones_are_known():
    targets = all_targets(read("Makefile"))
    assert set(DIRECT) <= set(targets)
    assert len(targets) > len(DIRECT)


def test_every_make_all_target_runs_in_a_ci_job():
    assert problems(read(".github/workflows/ci.yml"), read("Makefile")) == []


def test_guard_check_runs_in_the_terraform_job():
    workflow = read(".github/workflows/ci.yml")
    runs = {s.get("run", "") for s in steps(job_lines(workflow, "terraform"))}
    assert any("tf-guard-check" in run.split() for run in runs)
    runs = {s.get("run", "") for s in steps(job_lines(workflow, "test"))}
    assert not any("tf-guard-check" in run.split() for run in runs)


def test_the_parser_reads_every_step():
    workflow = read(".github/workflows/ci.yml")
    assert len(steps(job_lines(workflow, "test"))) == 12
    assert len(steps(job_lines(workflow, "terraform"))) == 8


@pytest.mark.parametrize(
    "old, new, problem",
    [
        (
            "      - run: make glue39\n",
            "      - run: make glue39\n        if: false\n",
            "job test has a step with if",
        ),
        (
            "      - run: pytest -rs\n",
            "      - if: false\n        run: pytest -rs\n",
            "job test has a step with if",
        ),
        (
            "      - run: mypy --strict src demo\n",
            "      - run: mypy --strict src demo\n        continue-on-error: true\n",
            "job test has a step with continue-on-error",
        ),
        (
            "    timeout-minutes: 20\n",
            "    timeout-minutes: 20\n    if: false\n",
            "job terraform has if",
        ),
        (
            "      - run: make demo demo-rejected\n",
            "      - run: make demo\n",
            "target demo-rejected runs in no CI job",
        ),
        (
            "      - run: ruff check .\n",
            "      - run: ruff check src\n",
            "command ruff check . runs in no CI job",
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 || true\n",
            "job test hides a failure: make glue39 || true",
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 ; true\n",
            "job test hides a failure: make glue39 ; true",
        ),
        (
            "          terraform version\n",
            "          set +e\n          terraform version\n",
            "job terraform hides a failure: set +e",
        ),
        (
            "          terraform version\n",
            "          set +o errexit\n          terraform version\n",
            "job terraform hides a failure: set +o errexit",
        ),
        (
            '      - run: test "$TEST_RESULT"',
            '      - run: set +eu\n      - run: test "$TEST_RESULT"',
            "job ci hides a failure: set +eu",
        ),
    ],
)
def test_a_changed_workflow_is_found(old, new, problem):
    workflow = read(".github/workflows/ci.yml")
    assert workflow.count(old) == 1
    assert problems(workflow.replace(old, new), read("Makefile")) == [problem]


def test_an_extra_recipe_command_is_found():
    makefile = read("Makefile")
    old = "\t. .venv/bin/activate && mypy --strict src demo\n"
    assert makefile.count(old) == 1
    changed = makefile.replace(old, old + "\tmypy --strict tests\n")
    assert problems(read(".github/workflows/ci.yml"), changed) == [
        "target types recipe is ['mypy --strict src demo', 'mypy --strict tests']",
        "command mypy --strict tests runs in no CI job",
    ]
