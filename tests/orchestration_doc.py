import re

from asl_helpers import ROOT

DOC = ROOT / "docs" / "orchestration.md"


def mapping() -> dict[str, str]:
    found: dict[str, str] = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and re.fullmatch(r"`[A-Za-z]+`", cells[0]):
            found[cells[0].strip("`")] = (
                cells[1].strip("`") if cells[1] != "none" else ""
            )
    return found
