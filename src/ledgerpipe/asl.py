import json
import re
import stat
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MAX_BYTES = 2_000_000
LIMIT = 80
PLACEHOLDER = re.compile(r"\$\{([^${}]*)\}")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TYPES = ("Task", "Choice", "Pass", "Succeed", "Fail", "Map")
STEPPING = ("Task", "Pass", "Map")
CATCHING = ("Task", "Map")


class AslError(ValueError):
    pass


def shown(value: object) -> str:
    return repr(value)[:LIMIT]


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise AslError(f"definition has a duplicate key {shown(key)}")
        found[key] = value
    return found


def _read(path: Path) -> str:
    where = shown(str(path))
    try:
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode):
            raise AslError(f"definition file {where} is not a regular file")
        if path.stat().st_size > MAX_BYTES:
            raise AslError(f"definition file {where} is larger than {MAX_BYTES} bytes")
        raw = path.read_bytes()
    except OSError:
        raise AslError(f"cannot read definition file {where}") from None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AslError(f"definition file {where} is not UTF-8 text") from None


def _fill(text: str, subs: Mapping[str, str]) -> str:
    for name, value in subs.items():
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise AslError(f"substitution name {shown(name)} is not a valid name")
        if not isinstance(value, str):
            raise AslError(f"substitution {shown(name)} must be text")
        text = text.replace("${" + name + "}", value)
    return text


def load_definition(path: Path, subs: Mapping[str, str]) -> dict[str, Any]:
    text = _fill(_read(path), subs)
    left = sorted(set(PLACEHOLDER.findall(text)))
    if left:
        names = ", ".join("${" + name + "}" for name in left)
        raise AslError(f"unsubstituted placeholders in definition: {names}"[:300])
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates)
    except json.JSONDecodeError as error:
        raise AslError(
            f"definition is not valid JSON: {error.msg} at line {error.lineno}"
            f" column {error.colno}"
        ) from None
    except RecursionError:
        raise AslError("definition is nested too deeply") from None
    if not isinstance(data, dict):
        raise AslError("definition must be an object")
    for key in ("StartAt", "States"):
        if key not in data:
            raise AslError(f"definition has no {shown(key)} key")
    return data


def _strings(value: object) -> list[str]:
    found: list[str] = []
    todo = [value]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, Mapping):
            for key, child in item.items():
                found.append(str(key))
                todo.append(child)
        elif isinstance(item, list):
            todo.extend(item)
    return found


def _targets(state: Mapping[str, Any]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if state.get("Type") in STEPPING and "Next" in state:
        out.append(("Next", state["Next"]))
    if state.get("Type") in CATCHING and isinstance(state.get("Catch"), list):
        for index, rule in enumerate(state["Catch"]):
            if isinstance(rule, Mapping):
                out.append((f"Catch[{index}] Next", rule.get("Next")))
    if state.get("Type") == "Choice":
        rules = state.get("Choices")
        for index, rule in enumerate(rules if isinstance(rules, list) else []):
            if isinstance(rule, Mapping):
                out.append((f"Choices[{index}] Next", rule.get("Next")))
        if "Default" in state:
            out.append(("Default", state["Default"]))
    return out


def _check_state(
    label: str, state: Mapping[str, Any], names: Mapping[str, Any], problems: list[str]
) -> None:
    kind = state.get("Type")
    if kind not in TYPES:
        problems.append(f"state {label} has unsupported Type {shown(kind)}")
        return
    if kind in STEPPING:
        if "End" in state:
            problems.append(
                f"state {label} uses End, which is not allowed: "
                "every path must reach Succeed or Fail"
            )
        elif "Next" not in state:
            problems.append(f"state {label} has no Next")
    if kind in CATCHING:
        for key in ("Retry", "Catch"):
            rules = state.get(key)
            if not isinstance(rules, list) or not rules:
                if kind == "Task" or key == "Catch":
                    problems.append(f"state {label} has no {key}")
    if kind == "Choice" and not isinstance(state.get("Choices"), list):
        problems.append(f"state {label} has no Choices list")
    for key in ("Catch", "Choices"):
        rules = state.get(key)
        for index, rule in enumerate(rules if isinstance(rules, list) else []):
            if not isinstance(rule, Mapping):
                problems.append(f"state {label} {key}[{index}] must be an object")
    for where, target in _targets(state):
        if not isinstance(target, str) or target not in names:
            problems.append(f"state {label} {where} {shown(target)} is not a state")
    for text in _strings(state):
        for name in PLACEHOLDER.findall(text):
            problems.append(f"unsubstituted placeholder '${{{name}}}' in state {label}")


def _find_cycle(names: Mapping[str, Any]) -> str:
    colour: dict[str, int] = {}
    for first in names:
        if first in colour:
            continue
        colour[first] = 1
        stack = [(first, iter(_next_names(names, first)))]
        while stack:
            name, children = stack[-1]
            child = next(children, None)
            if child is None:
                colour[name] = 2
                stack.pop()
            elif colour.get(child) == 1:
                return child
            elif child not in colour:
                colour[child] = 1
                stack.append((child, iter(_next_names(names, child))))
    return ""


def _next_names(names: Mapping[str, Any], name: str) -> list[str]:
    state = names[name]
    if not isinstance(state, Mapping):
        return []
    return [t for _, t in _targets(state) if isinstance(t, str) and t in names]


def _scope(prefix: str, scope: object, problems: list[str]) -> None:
    if not isinstance(scope, Mapping):
        problems.append(f"{prefix}definition must be an object")
        return
    names = scope.get("States")
    if not isinstance(names, Mapping) or not names:
        problems.append(f"{prefix}States must be a non-empty object")
        return
    start = scope.get("StartAt")
    if not isinstance(start, str) or start not in names:
        problems.append(f"{prefix}StartAt {shown(start)} is not a state")
    for name, state in names.items():
        label = shown(prefix + str(name))
        if not isinstance(state, Mapping):
            problems.append(f"state {label} must be an object")
            continue
        _check_state(label, state, names, problems)
        if state.get("Type") == "Map":
            inner = state.get("ItemProcessor")
            if inner is None:
                problems.append(f"state {label} has no ItemProcessor")
            else:
                _scope(f"{prefix}{name}/", inner, problems)
    _reach(prefix, names, start, problems)
    loop = _find_cycle(names)
    if loop:
        problems.append(f"cycle through state {shown(prefix + loop)}")


def _reach(
    prefix: str, names: Mapping[str, Any], start: object, problems: list[str]
) -> None:
    if not isinstance(start, str) or start not in names:
        return
    seen = {start}
    todo = deque([start])
    while todo:
        for child in _next_names(names, todo.popleft()):
            if child not in seen:
                seen.add(child)
                todo.append(child)
    for name in names:
        if name not in seen:
            problems.append(f"state {shown(prefix + str(name))} is not reachable")


def validate(defn: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    _scope("", defn, problems)
    return problems


def _outcome(name: str, state: Mapping[str, Any], outcomes: Mapping[str, str]) -> str:
    kind = state["Type"]
    if name not in outcomes:
        return ""
    value = outcomes[name]
    if not isinstance(value, str):
        raise AslError(f"outcome for state {shown(name)} must be text")
    if kind in CATCHING:
        if value not in ("ok", "fail"):
            raise AslError(
                f"outcome {shown(value)} for state {shown(name)} must be 'ok' or 'fail'"
            )
    elif kind == "Choice":
        wanted = [t for _, t in _targets(state)]
        if value not in wanted:
            raise AslError(
                f"outcome {shown(value)} for Choice {shown(name)} "
                "is not one of its targets"
            )
    else:
        raise AslError(f"state {shown(name)} of type {kind} takes no outcome")
    return value


def walk(defn: Mapping[str, Any], outcomes: Mapping[str, str]) -> list[str]:
    problems = validate(defn)
    if problems:
        raise AslError(f"definition is invalid: {problems[0]}")
    names = defn["States"]
    for name in outcomes:
        if name not in names:
            raise AslError(f"outcomes name an unknown state {shown(name)}")
    visited: list[str] = []
    current = defn["StartAt"]
    while True:
        visited.append(current)
        state = names[current]
        kind = state["Type"]
        outcome = _outcome(current, state, outcomes)
        if kind in ("Succeed", "Fail"):
            return visited
        if kind == "Choice":
            if outcome:
                current = outcome
            elif "Default" in state:
                current = state["Default"]
            else:
                raise AslError(f"Choice {shown(current)} needs an outcome: no Default")
        elif outcome == "fail":
            current = state["Catch"][0]["Next"]
        else:
            current = state["Next"]
