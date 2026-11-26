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
RUN_WORD = re.compile(r"""(?<![\w.-])["']?run["']?\s*:""")
RUN_LINE = re.compile(r"^(?: {6}- | {8})run: (\S.*)$")
SHELL_KEY = re.compile(r"""(?<![\w.-])["']?shell["']?\s*:""")
MAKE_RUN = re.compile(r"make(?: [a-z][a-z0-9-]*)+")
CI_RUN = 'test "$TEST_RESULT" = "success" && test "$TERRAFORM_RESULT" = "success"'
PINNED = (
    "uv venv --clear --seed --python 3.12 .venv",
    'echo "$PWD/.venv/bin" >> "$GITHUB_PATH"',
    'uv pip install --python .venv/bin/python -e ".[dev]"',
    "ruff check .",
    "ruff format --check .",
    "mypy --strict src demo",
    "pytest -rs",
    r'''mkdir -p "$RUNNER_TEMP/tf-cache" "$RUNNER_TEMP/tf-data"
echo "TF_PLUGIN_CACHE_DIR=$RUNNER_TEMP/tf-cache" >> "$GITHUB_ENV"
echo "TF_DATA_DIR=$RUNNER_TEMP/tf-data" >> "$GITHUB_ENV"''',
    "terraform version\n"
    "v=$(terraform version -json | python3 -c "
    """'import json,sys; print(json.load(sys.stdin)["terraform_version"])')\n"""
    r"""if [ "$(printf '%s\n1.7.0\n' "$v" | sort -V | head -n 1)" != "1.7.0" ]; then
  echo "terraform $v is too old: version 1.7 or newer is needed for mock providers" >&2
  exit 1
fi""",
    r'''uv venv --clear --python 3.12 "$RUNNER_TEMP/checkov-venv"
uv pip install --quiet --python "$RUNNER_TEMP/checkov-venv/bin/python" "checkov==3.4.11"
echo "$RUNNER_TEMP/checkov-venv/bin" >> "$GITHUB_PATH"
echo "TFLINT_PLUGIN_DIR=$RUNNER_TEMP/tflint-plugins" >> "$GITHUB_ENV"
mkdir -p "$RUNNER_TEMP/tflint-plugins"''',
    CI_RUN,
)
CI_JOB = (
    """    name: ci
    needs: [test, terraform]
    if: always()
    timeout-minutes: 5
    runs-on: ${{ github.event.repository.private && """
    """fromJSON('["self-hosted","tuzunko-local"]') || 'ubuntu-latest' }}
    env:
      TEST_RESULT: ${{ needs.test.result }}
      TERRAFORM_RESULT: ${{ needs.terraform.result }}
    steps:
      - run: """ + CI_RUN
)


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


def not_allowed(workflow):
    found = []
    lines = workflow.split("\n")
    at = 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if "continue-on-error" in line:
            found.append("continue-on-error is used")
        if SHELL_KEY.search(line):
            found.append("a shell key is used")
        if not RUN_WORD.search(line):
            continue
        key = RUN_LINE.match(line)
        if not key:
            found.append(f"run key in another form: {line.strip()}")
            continue
        body = []
        while at < len(lines) and (
            not lines[at].strip() or lines[at].startswith(" " * 9)
        ):
            body.append(lines[at])
            at += 1
        while body and not body[-1].strip():
            body.pop()
        value = key.group(1)
        if value == "|":
            value = "\n".join(more[10:] for more in body)
        elif value.startswith(("|", ">")):
            found.append(f"block style is not allowed: {value}")
            continue
        elif body:
            found.append(f"run goes on to more lines: {value}")
            continue
        if not MAKE_RUN.fullmatch(value) and value not in PINNED:
            found.append(f"run is not allowed: {value}")
    return found


def problems(workflow, makefile):
    found = not_allowed(workflow)
    ci = "\n".join(job_lines(workflow, "ci")).rstrip()
    if ci != CI_JOB:
        found.append("the ci job text changed")
    runs = []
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
    "old, new, expected",
    [
        (
            "      - run: make glue39\n",
            "      - run: make glue39\n        if: false\n",
            ["job test has a step with if"],
        ),
        (
            "      - run: pytest -rs\n",
            "      - if: false\n        run: pytest -rs\n",
            ["job test has a step with if"],
        ),
        (
            "      - run: mypy --strict src demo\n",
            "      - run: mypy --strict src demo\n        continue-on-error: true\n",
            [
                "continue-on-error is used",
                "job test has a step with continue-on-error",
            ],
        ),
        (
            "    timeout-minutes: 20\n",
            "    timeout-minutes: 20\n    if: false\n",
            ["job terraform has if"],
        ),
        (
            "      - run: make demo demo-rejected\n",
            "      - run: make demo\n",
            ["target demo-rejected runs in no CI job"],
        ),
        (
            "      - run: ruff check .\n",
            "      - run: ruff check src\n",
            [
                "run is not allowed: ruff check src",
                "command ruff check . runs in no CI job",
            ],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 || true\n",
            ["run is not allowed: make glue39 || true"],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 ; :\n",
            ["run is not allowed: make glue39 ; :"],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 | tee log\n",
            ["run is not allowed: make glue39 | tee log"],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39 &\n",
            ["run is not allowed: make glue39 &"],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make -i glue39\n",
            [
                "run is not allowed: make -i glue39",
            ],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39\n          || true\n",
            ["run goes on to more lines: make glue39"],
        ),
        (
            "      - run: make glue39\n",
            "      - run: >\n          make glue39\n          || true\n",
            [
                "block style is not allowed: >",
                "target glue39 runs in no CI job",
            ],
        ),
        (
            "      - run: make glue39\n",
            "      - {run: make glue39 || true}\n",
            [
                "run key in another form: - {run: make glue39 || true}",
                "target glue39 runs in no CI job",
            ],
        ),
        (
            "      - run: make glue39\n",
            "      - run: make glue39\n        shell: bash {0}\n",
            ["a shell key is used"],
        ),
        (
            "      - run: |\n          terraform version\n",
            "      - run: |\n          set -x +e\n          terraform version\n",
            ["run is not allowed: set -x +e\n"],
        ),
        (
            "      - run: |\n          terraform version\n",
            "      - run: |-\n          set +e\n          terraform version\n",
            ["block style is not allowed: |-"],
        ),
        (
            "    timeout-minutes: 5\n",
            "    timeout-minutes: 5\n    continue-on-error: true\n",
            ["continue-on-error is used", "the ci job text changed"],
        ),
        (
            '      - run: test "$TEST_RESULT" = "success"'
            ' && test "$TERRAFORM_RESULT" = "success"\n',
            "      - run: true\n",
            ["run is not allowed: true", "the ci job text changed"],
        ),
        (
            "      TEST_RESULT: ${{ needs.test.result }}\n",
            "      TEST_RESULT: success\n",
            ["the ci job text changed"],
        ),
    ],
)
def test_a_changed_workflow_is_found(old, new, expected):
    workflow = read(".github/workflows/ci.yml")
    assert workflow.count(old) == 1
    found = problems(workflow.replace(old, new), read("Makefile"))
    assert len(found) == len(expected), found
    for got, wanted in zip(found, expected):
        if wanted.endswith("\n"):
            assert got.startswith(wanted), got
        else:
            assert got == wanted


def test_an_extra_recipe_command_is_found():
    makefile = read("Makefile")
    old = "\t. .venv/bin/activate && mypy --strict src demo\n"
    assert makefile.count(old) == 1
    changed = makefile.replace(old, old + "\tmypy --strict tests\n")
    assert problems(read(".github/workflows/ci.yml"), changed) == [
        "target types recipe is ['mypy --strict src demo', 'mypy --strict tests']",
        "command mypy --strict tests runs in no CI job",
    ]
