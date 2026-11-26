import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOT = "docs/screenshots/run-report.png"
KEPT = {"IHDR", "PLTE", "tRNS", "IDAT", "IEND", "sRGB", "gAMA", "pHYs"}


def chunks(data: bytes) -> list[str]:
    found = []
    at = 8
    while at < len(data):
        size = int.from_bytes(data[at : at + 4], "big")
        found.append(data[at + 4 : at + 8].decode("latin-1"))
        at += 12 + size
    assert at == len(data)
    return found


def visible(folder: Path) -> list[Path]:
    return [
        p
        for p in folder.iterdir()
        if p.name != ".DS_Store" and not p.name.startswith("._")
    ]


def test_dot_files_are_ignored(tmp_path: Path) -> None:
    for name in (".DS_Store", "._shot.png", ".hidden.png", "shot.png"):
        (tmp_path / name).write_bytes(b"x")
    kept = [tmp_path / ".hidden.png", tmp_path / "shot.png"]
    assert sorted(visible(tmp_path)) == kept


def test_the_screenshot_is_a_small_png_with_no_metadata() -> None:
    shots = visible(ROOT / "docs" / "screenshots")
    assert shots == [ROOT / SHOT]
    data = (ROOT / SHOT).read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) < 300 * 1024
    found = chunks(data)
    assert (found[0], found[-1]) == ("IHDR", "IEND")
    assert set(found) <= KEPT


def test_the_readme_shows_the_screenshot_near_the_top() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    head = readme.split("## Quickstart")[0]
    image = re.search(rf"!\[([^\]]+)\]\({re.escape(SHOT)}\)", head)
    assert image
    assert "synthetic data" in image.group(1)


def test_the_built_list_in_the_readme_is_short() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    part = readme.split("Status:")[1].split("![")[0]
    lines = part.split("Built:")[1].strip().split("\n\n")[0].splitlines()
    assert len([line for line in lines if line.startswith("- ")]) == 3
    assert len(lines) <= 6


def test_there_is_a_bug_report_template() -> None:
    folder = ROOT / ".github" / "ISSUE_TEMPLATE"
    text = (folder / "bug_report.yml").read_text(encoding="utf-8")
    assert text.startswith("name: Bug report\ndescription: ")
    ids = re.findall(r"^    id: (\w+)$", text, re.MULTILINE)
    assert ids == ["what", "command", "version", "output"]
    assert "Do not paste real company data" in text
