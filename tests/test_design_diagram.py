import re

import pytest

from asl_helpers import ROOT, real_definition
from conftest import exact
from ledgerpipe.asl import _targets

DESIGN = ROOT / "docs" / "design.md"
EDGE = re.compile(r"^\s*(\w+)\s+(?:-->|-\.->|--[^>]*-->|-\.[^>]*\.->)\s+(\w+)\s*$")
NODE = re.compile(r"^ {4}(\w+)(?:\[[^\[\]]*\]|\{[^{}]*\}|\(\[[^\[\]]*\]\))$")
DECLARED = re.compile(r"^\s*(\w+)(?:\[[^\[\]]*\]|\{[^{}]*\}|\(\[[^\[\]]*\]\))$")
WORD = re.compile(r"\w+")


def text() -> str:
    return DESIGN.read_text(encoding="utf-8")


def block(source: str) -> list[str]:
    found = re.search(r"```mermaid\n(.*?)```", source, re.DOTALL)
    assert found, "no mermaid block in docs/design.md"
    return found.group(1).splitlines()


def read(lines: list[str], states: set[str]) -> tuple[set[str], set[tuple[str, str]]]:
    names: set[str] = set()
    edges: set[tuple[str, str]] = set()
    inside = False
    declared = {m.group(1) for line in lines if (m := DECLARED.match(line))}
    for line in lines:
        if line.startswith("  subgraph sm["):
            inside = True
        elif inside and line == "  end":
            inside = False
        elif inside:
            found = NODE.match(line)
            if not found:
                raise ValueError(f"unreadable line in the state subgraph: {line!r}")
            names.add(found.group(1))
        else:
            found = EDGE.match(line)
            if found:
                pair = (found.group(1), found.group(2))
                if set(pair) <= states:
                    edges.add(pair)
                elif set(pair) & states and not set(pair) <= states | declared:
                    raise ValueError(f"unknown node next to a state: {line!r}")
            elif states & set(WORD.findall(line)):
                raise ValueError(f"unreadable line between states: {line!r}")
    return names, edges


def states() -> set[str]:
    return set(real_definition()["States"])


def test_diagram_draws_every_state_and_no_other() -> None:
    names, _ = read(block(text()), states())
    assert names == states()


def test_diagram_edges_between_states_match_the_state_machine() -> None:
    _, drawn = read(block(text()), states())
    wanted = set()
    for name, state in real_definition()["States"].items():
        for _, target in _targets(state):
            wanted.add((name, target))
    assert drawn == wanted


@pytest.mark.parametrize(
    "line, where",
    [
        ("  Transform ==> SwapSilver", "between states"),
        ("  Transform -->|Glue| SwapSilver", "between states"),
        ("  CopyToBronze --> Transform --> SwapSilver", "between states"),
        ("  QualityGate & CopyToBronze --> ReportFailed", "between states"),
        ("    Extra[Extra] --> Transform", "in the state subgraph"),
        ("    Odd[Odd]:::warn", "in the state subgraph"),
    ],
)
def test_unreadable_lines_fail(line: str, where: str) -> None:
    lines = block(text())
    at = lines.index(
        "  end", lines.index("  subgraph sm[Step Functions ledgerpipe-run]")
    )
    if where == "between states":
        lines.append(line)
    else:
        lines.insert(at, line)
    message = f"unreadable line {where}: {line!r}"
    with pytest.raises(ValueError, match=exact(message)):
        read(lines, states())


@pytest.mark.parametrize(
    "line",
    [
        "  Transform --> SwapSlver",
        "  Transfrom --> SwapSilver",
        "  CopyToBronze -. Catch .-> ReportFail",
        "  Transform -- job --> Nowhere",
    ],
)
def test_edge_with_one_state_and_an_unknown_node_fails(line: str) -> None:
    lines = [*block(text()), line]
    message = f"unknown node next to a state: {line!r}"
    with pytest.raises(ValueError, match=exact(message)):
        read(lines, states())


def test_edges_to_other_nodes_and_chains_without_states_are_read() -> None:
    lines = ["    BR[bronze]", "    SI[silver]", "  L --> EB --> OL"]
    lines += ["  CopyToBronze --> BR", "  Transform -- job --> SI"]
    assert read(lines, states()) == (set(), set())
