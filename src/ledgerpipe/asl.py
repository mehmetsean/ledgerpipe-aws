import errno
import json
import os
import re
import stat
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

MAX_BYTES = 1_048_576
LIMIT = 80
NAME_LIMIT = 80
PLACEHOLDER = re.compile(r"\$\{([^${}]*)\}")
TOKEN = re.compile(r"\$\$\{|\$\{([^${}]*)\}")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TYPES = ("Task", "Choice", "Pass", "Succeed", "Fail", "Map")
STEPPING = ("Task", "Pass", "Map")
CATCHING = ("Task", "Map")
UNCAUGHT = ("States.Runtime", "States.DataLimitExceeded")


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
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise AslError(f"definition file {where} is not a regular file") from None
        raise AslError(f"cannot read definition file {where}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise AslError(f"definition file {where} is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError:
        raise AslError(f"cannot read definition file {where}") from None
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        raise AslError(f"definition file {where} is larger than {MAX_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AslError(f"definition file {where} is not UTF-8 text") from None


def _values(subs: Mapping[str, str], raw: Mapping[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for is_raw, group in ((False, subs), (True, raw)):
        for name, value in group.items():
            if not isinstance(name, str) or not NAME.fullmatch(name):
                raise AslError(f"substitution name {shown(name)} is not a valid name")
            if name in values:
                raise AslError(f"substitution {shown(name)} is given twice")
            if not isinstance(value, str):
                raise AslError(f"substitution {shown(name)} must be text")
            if not is_raw:
                values[name] = json.dumps(value)[1:-1]
                continue
            try:
                json.loads(value)
            except (ValueError, RecursionError):
                raise AslError(
                    f"raw substitution {shown(name)} is not valid JSON"
                ) from None
            values[name] = value
    return values


def _fill(text: str, subs: Mapping[str, str], raw: Mapping[str, str]) -> str:
    values = _values(subs, raw)
    used: set[str] = set()
    left: set[str] = set()

    def swap(found: re.Match[str]) -> str:
        if found.group(0) == "$${":
            raise AslError("the escape '$${' is not supported in the definition")
        name = found.group(1)
        if name in values:
            used.add(name)
            return values[name]
        left.add(name)
        return found.group(0)

    text = TOKEN.sub(swap, text)
    if left:
        names = ", ".join("${" + name + "}" for name in sorted(left))
        raise AslError(f"unsubstituted placeholders in definition: {names}"[:300])
    if set(values) - used:
        names = ", ".join(sorted(set(values) - used))
        raise AslError(f"substitutions not used in the definition: {names}"[:300])
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise AslError(f"definition is larger than {MAX_BYTES} bytes after filling")
    return text


def load_definition(
    path: Path, subs: Mapping[str, str], raw: Mapping[str, str] | None = None
) -> dict[str, Any]:
    text = _fill(_read(path), subs, raw or {})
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


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _whole(value: object, least: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _rules(label: str, state: Mapping[str, Any], key: str, problems: list[str]) -> None:
    rules = state.get(key)
    if not isinstance(rules, list):
        return
    for index, rule in enumerate(rules):
        where = f"state {label} {key}[{index}]"
        if not isinstance(rule, Mapping):
            problems.append(f"{where} must be an object")
            continue
        errors = rule.get("ErrorEquals")
        if not isinstance(errors, list) or not errors or not all(map(_text, errors)):
            problems.append(f"{where} ErrorEquals must be a non-empty list of text")
        elif "States.ALL" in errors:
            if len(errors) > 1:
                problems.append(f"{where} has States.ALL, which must be alone")
            if index != len(rules) - 1:
                problems.append(
                    f"{where} has States.ALL, which must be in the last rule"
                )
        if key != "Retry":
            continue
        if "IntervalSeconds" in rule and not _whole(rule["IntervalSeconds"], 1):
            problems.append(
                f"{where} IntervalSeconds must be a whole number, 1 or more"
            )
        if "MaxAttempts" in rule and not _whole(rule["MaxAttempts"], 0):
            problems.append(f"{where} MaxAttempts must be a whole number, 0 or more")
        rate = rule.get("BackoffRate")
        if "BackoffRate" in rule and (
            isinstance(rate, bool) or not isinstance(rate, int | float) or rate < 1
        ):
            problems.append(f"{where} BackoffRate must be a number, 1.0 or more")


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
    if kind == "Task" and not _text(state.get("Resource")):
        problems.append(f"state {label} has no Resource")
    if kind == "Fail":
        for key in ("Error", "Cause"):
            if key in state and not isinstance(state[key], str):
                problems.append(f"state {label} {key} must be text")
    if kind == "Choice" and not isinstance(state.get("Choices"), list):
        problems.append(f"state {label} has no Choices list")
    for key in ("Retry", "Catch"):
        _rules(label, state, key, problems)
    choices = state.get("Choices")
    for index, rule in enumerate(choices if isinstance(choices, list) else []):
        if not isinstance(rule, Mapping):
            problems.append(f"state {label} Choices[{index}] must be an object")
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
        if len(str(name)) > NAME_LIMIT:
            problems.append(
                f"state name {shown(name)} is longer than {NAME_LIMIT} characters"
            )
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


def _outcome(key: str, state: Mapping[str, Any], outcomes: Mapping[str, str]) -> str:
    kind = state["Type"]
    if key not in outcomes:
        return ""
    value = outcomes[key]
    if not isinstance(value, str):
        raise AslError(f"outcome for state {shown(key)} must be text")
    if kind in CATCHING:
        failed = value.startswith("fail:") and len(value) > len("fail:")
        if value not in ("ok", "fail") and not failed:
            raise AslError(
                f"outcome {shown(value)} for state {shown(key)} "
                "must be 'ok', 'fail' or 'fail:<error name>'"
            )
    elif kind == "Choice":
        wanted = [t for _, t in _targets(state)]
        if value not in wanted:
            raise AslError(
                f"outcome {shown(value)} for Choice {shown(key)} "
                "is not one of its targets"
            )
    else:
        raise AslError(f"state {shown(key)} of type {kind} takes no outcome")
    return value


def _flatten(prefix: str, scope: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    found: dict[str, Mapping[str, Any]] = {}
    for name, state in scope["States"].items():
        found[prefix + name] = state
        if state["Type"] == "Map":
            found.update(_flatten(f"{prefix}{name}/", state["ItemProcessor"]))
    return found


def _matches(names: list[str], error: str) -> bool:
    if error in names:
        return True
    if "States.ALL" in names and error not in UNCAUGHT:
        return True
    return "States.TaskFailed" in names and error != "States.Timeout"


def _caught(key: str, state: Mapping[str, Any], error: str) -> str:
    for rule in state["Catch"]:
        if _matches(rule["ErrorEquals"], error):
            return str(rule["Next"])
    raise AslError(f"error {shown(error)} in state {shown(key)} matches no Catch rule")


def _run(
    prefix: str,
    scope: Mapping[str, Any],
    outcomes: Mapping[str, str],
    visited: list[str],
) -> str:
    names = scope["States"]
    current = scope["StartAt"]
    while True:
        key = prefix + current
        visited.append(key)
        state = names[current]
        kind = state["Type"]
        outcome = _outcome(key, state, outcomes)
        if kind == "Succeed":
            return ""
        if kind == "Fail":
            return str(state.get("Error") or "States.TaskFailed")
        if kind == "Choice":
            if outcome:
                current = outcome
            elif "Default" in state:
                current = state["Default"]
            else:
                raise AslError(f"Choice {shown(key)} needs an outcome: no Default")
            continue
        error = ""
        if outcome.startswith("fail"):
            error = outcome[len("fail:") :] or "States.TaskFailed"
        elif kind == "Map":
            error = _run(f"{key}/", state["ItemProcessor"], outcomes, visited)
        current = _caught(key, state, error) if error else state["Next"]


def walk(defn: Mapping[str, Any], outcomes: Mapping[str, str]) -> list[str]:
    problems = validate(defn)
    if problems:
        raise AslError(f"definition is invalid: {problems[0]}")
    known = _flatten("", defn)
    for name in outcomes:
        if name not in known:
            raise AslError(f"outcomes name an unknown state {shown(name)}")
    visited: list[str] = []
    _run("", defn, outcomes, visited)
    return visited
