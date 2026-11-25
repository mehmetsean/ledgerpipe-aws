import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAM_TF = ROOT / "infra" / "modules" / "iam" / "main.tf"
IAM_DOC = ROOT / "docs" / "iam.md"
HEADING = "### Wildcards in role policies"
LITERAL = re.compile(r'"([^"\n]*\*[^"\n]*)"')
ROW = re.compile(r"^\| `([^`]+)` \|", re.MULTILINE)


def terraform_tails(text: str) -> set[str]:
    return {m.group(1).rsplit("}", 1)[-1] for m in LITERAL.finditer(text)}


def doc_tails(text: str) -> set[str]:
    start = text.index(HEADING)
    end = text.find("\n### ", start + 1)
    section = text[start : end if end != -1 else len(text)]
    return set(ROW.findall(section))


def problems(tf_text: str, doc_text: str) -> list[str]:
    found = terraform_tails(tf_text)
    listed = doc_tails(doc_text)
    out = [f"not in docs/iam.md: {t}" for t in sorted(found - listed)]
    out += [f"not in iam main.tf: {t}" for t in sorted(listed - found)]
    return out


def test_every_wildcard_in_the_role_policies_is_documented():
    tf = IAM_TF.read_text(encoding="utf-8")
    assert len(terraform_tails(tf)) >= 10
    assert problems(tf, IAM_DOC.read_text(encoding="utf-8")) == []


def test_a_new_wildcard_in_terraform_is_reported():
    tf = IAM_TF.read_text(encoding="utf-8") + '\nx = "${local.lake}/extra/*"\n'
    doc = IAM_DOC.read_text(encoding="utf-8")
    assert problems(tf, doc) == ["not in docs/iam.md: /extra/*"]


def test_a_stale_row_in_the_docs_is_reported():
    tf = IAM_TF.read_text(encoding="utf-8")
    doc = IAM_DOC.read_text(encoding="utf-8").replace(
        "| `/code/*` |", "| `/other/*` |", 1
    )
    assert problems(tf, doc) == [
        "not in docs/iam.md: /code/*",
        "not in iam main.tf: /other/*",
    ]
