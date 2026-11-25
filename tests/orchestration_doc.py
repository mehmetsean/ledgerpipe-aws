import re

from asl_helpers import ROOT

DOC = ROOT / "docs" / "orchestration.md"
STATE = re.compile(r"`[A-Za-z]+`")
TASK = re.compile(r"`[a-z_]+`|none")
CALL = re.compile(r"`([a-z_.]+)`")


def section(text: str, title: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(f"## {title}")
    found: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            found.append(line)
    return found[2:]


def cells(line: str, count: int) -> list[str]:
    found = [cell.strip() for cell in line.strip().strip("|").split("|")]
    if len(found) != count:
        raise ValueError(f"table row has {len(found)} cells, not {count}: {line!r}")
    return found


def parse_mapping(text: str) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for line in section(text, "State to DAG task"):
        state, task, calls = cells(line, 3)
        if not STATE.fullmatch(state):
            raise ValueError(f"bad state cell in row: {line!r}")
        if not TASK.fullmatch(task):
            raise ValueError(f"bad task cell in row: {line!r}")
        first = CALL.match(calls)
        if task != "none" and not first:
            raise ValueError(f"no call named in row: {line!r}")
        name = state.strip("`")
        if name in found:
            raise ValueError(f"state {name} is listed twice")
        found[name] = (
            "" if task == "none" else task.strip("`"),
            first.group(1) if first else "",
        )
    return found


def mapping() -> dict[str, str]:
    text = DOC.read_text(encoding="utf-8")
    return {state: task for state, (task, _) in parse_mapping(text).items()}


def calls() -> dict[str, str]:
    text = DOC.read_text(encoding="utf-8")
    return {task: call for task, call in parse_mapping(text).values() if task}


def parse_walks(text: str) -> list[tuple[str, str, str]]:
    return [
        (case, outcomes, last.strip("`"))
        for case, outcomes, last in (
            cells(line, 3) for line in section(text, "ASL walk")
        )
    ]
