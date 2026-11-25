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


DOC_ROLES = {"Glue job": "glue", "state machine": "state_machine"}
POLICY = re.compile(r'data "aws_iam_policy_document" "(\w+)" \{(.*?)\n\}\n', re.DOTALL)
ACTIONS = re.compile(r"actions\s*=\s*\[([^\]]*)\]")
ACTION_ROW = re.compile(
    r"^\| (`?[^|]+?`?) \| ((?:`[a-z0-9]+:[A-Za-z]+`(?:, )?)+) \|", re.MULTILINE
)


def terraform_actions(text: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name, body in POLICY.findall(text):
        found = set()
        for group in ACTIONS.findall(body):
            found |= set(re.findall(r'"([^"]+)"', group))
        out[name] = {a for a in found if not a.startswith("kms:")}
    return out


def doc_actions(text: str) -> dict[str, set[str]]:
    start = text.index("## Role policies")
    end = text.index("### Wildcards in role policies")
    out: dict[str, set[str]] = {}
    for role, actions in ACTION_ROW.findall(text[start:end]):
        name = role.strip("`")
        key = DOC_ROLES.get(name, name)
        out.setdefault(key, set()).update(re.findall(r"`([^`]+)`", actions))
    return out


def action_problems(tf_text: str, doc_text: str) -> list[str]:
    tf = terraform_actions(tf_text)
    doc = doc_actions(doc_text)
    out = []
    for role, listed in sorted(doc.items()):
        if role not in tf:
            out.append(f"unknown role in docs/iam.md: {role}")
        elif tf[role] != listed:
            out.append(f"actions differ for {role}: {sorted(tf[role] ^ listed)}")
    out += [
        f"role missing in docs/iam.md: {r}"
        for r in sorted(tf)
        if r not in doc and r not in ("assume", "logs", "glue_logs")
    ]
    return out


def test_action_table_matches_the_role_policies():
    tf = IAM_TF.read_text(encoding="utf-8")
    doc = IAM_DOC.read_text(encoding="utf-8")
    assert len(doc_actions(doc)) == 7
    assert action_problems(tf, doc) == []


def test_a_changed_action_is_reported():
    tf = IAM_TF.read_text(encoding="utf-8")
    doc = IAM_DOC.read_text(encoding="utf-8").replace(
        "`s3:GetObject`, `s3:GetObjectTagging` | landing `batches/*` |",
        "`s3:GetObject` | landing `batches/*` |",
        1,
    )
    assert action_problems(tf, doc) == [
        "actions differ for quality_gate: ['s3:GetObjectTagging']"
    ]
