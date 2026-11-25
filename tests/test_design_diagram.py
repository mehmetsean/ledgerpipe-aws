import re

from asl_helpers import ROOT, real_definition
from ledgerpipe.asl import _targets

DESIGN = ROOT / "docs" / "design.md"
EDGE = re.compile(r"^\s*(\w+)\s+(?:-->|-\.->|--[^>]*-->|-\.[^>]*\.->)\s+(\w+)\s*$")
NODE = re.compile(r"^ {4}(\w+)[\[\{\(]")


def block() -> list[str]:
    text = DESIGN.read_text(encoding="utf-8")
    found = re.search(r"```mermaid\n(.*?)```", text, re.DOTALL)
    assert found, "no mermaid block in docs/design.md"
    return found.group(1).splitlines()


def drawn_states() -> set[str]:
    names: set[str] = set()
    inside = False
    for line in block():
        if line.startswith("  subgraph sm["):
            inside = True
        elif inside and line == "  end":
            break
        elif inside:
            found = NODE.match(line)
            if found:
                names.add(found.group(1))
    return names


def test_diagram_draws_every_state_and_no_other() -> None:
    assert drawn_states() == set(real_definition()["States"])


def test_diagram_edges_between_states_match_the_state_machine() -> None:
    states = set(real_definition()["States"])
    drawn = set()
    for line in block():
        found = EDGE.match(line)
        if found and found.group(1) in states and found.group(2) in states:
            drawn.add((found.group(1), found.group(2)))
    wanted = set()
    for name, state in real_definition()["States"].items():
        for _, target in _targets(state):
            wanted.add((name, target))
    assert drawn == wanted
