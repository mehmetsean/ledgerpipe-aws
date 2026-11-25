import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

SYNTHETIC = "This report was built from synthetic data."
LOCAL = (
    "Local run with moto and DuckDB and no AWS account. "
    "This code has never run on a real AWS account."
)
LICENSE = (
    "All rights reserved. You may view the code and run it to evaluate it. "
    "Commercial use needs a paid license from Mehmet Tuzunkan: "
    "https://www.linkedin.com/in/mstuzunkan"
)
DISCLAIMER = (
    "Decision support only. Not legal, tax, accounting or assurance advice. "
    "No guarantee of compliance."
)
HIDDEN = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?")
BADGES = {"succeeded": "pass", "rejected": "fail", "failed": "fail"}

TOKENS = """:root {
  color-scheme: light dark;
  --color-bg: #f5f7fa;
  --color-surface: #ffffff;
  --color-text: #1a1d23;
  --color-muted: #4a5160;
  --color-border: #767e8c;
  --color-accent: #0b5cad;
  --color-accent-text: #ffffff;
  --color-accent-soft: #e6f0fb;
  --color-pass: #14663a;
  --color-fail: #a61b1b;
  --color-bar: #0b5cad;
  --color-focus: #0b5cad;
  --space-1: 0.25rem;
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
  --space-5: 1.5rem;
  --space-6: 2rem;
  --radius: 0.5rem;
  --control-height: 2.75rem;
  --text-sm: 0.875rem;
  --text-base: 1rem;
  --text-lg: 1.25rem;
  --text-xl: 1.75rem;
  --font-sans: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  --font-mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  --focus-ring: 0 0 0 3px var(--color-bg), 0 0 0 5px var(--color-focus);
}

@media (prefers-color-scheme: dark) {
  :root {
    --color-bg: #12151b;
    --color-surface: #1b1f27;
    --color-text: #e8eaee;
    --color-muted: #aab1bf;
    --color-border: #7d8594;
    --color-accent: #7db4f0;
    --color-accent-text: #0b1220;
    --color-accent-soft: #1d2a3b;
    --color-pass: #6fd49a;
    --color-fail: #ff9b9b;
    --color-bar: #7db4f0;
    --color-focus: #9cc8f5;
  }
}
"""

STYLE = """*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  line-height: 1.5;
  color: var(--color-text);
  background: var(--color-bg);
  overflow-wrap: anywhere;
}
header, footer { background: var(--color-surface); }
header { border-bottom: 1px solid var(--color-border); }
footer { border-top: 1px solid var(--color-border); margin-top: var(--space-6); }
main, header > div, footer > div {
  max-width: 60rem;
  margin: 0 auto;
  padding: var(--space-4);
}
h1 { font-size: var(--text-xl); line-height: 1.2; margin: 0 0 var(--space-2); }
h2 { font-size: var(--text-lg); margin: var(--space-6) 0 var(--space-2); }
h3 { font-size: var(--text-base); margin: var(--space-5) 0 var(--space-2); }
p { margin: 0 0 var(--space-3); }
.lead, .muted, footer p { color: var(--color-muted); }
footer p { font-size: var(--text-sm); }
:focus-visible { outline: 2px solid transparent; box-shadow: var(--focus-ring); }
.skip {
  position: absolute;
  left: var(--space-2);
  top: -6rem;
  padding: var(--space-2) var(--space-3);
  background: var(--color-accent);
  color: var(--color-accent-text);
  border-radius: var(--radius);
}
.skip:focus { top: var(--space-2); }
.note {
  background: var(--color-accent-soft);
  border-left: 4px solid var(--color-accent);
  border-radius: var(--radius);
  padding: var(--space-3) var(--space-4);
  font-size: var(--text-sm);
  margin: var(--space-3) 0 0;
}
.card {
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  padding: var(--space-4);
  margin-top: var(--space-3);
}
.card > :last-child { margin-bottom: 0; }
.card > h2 { margin-top: 0; }
.badge {
  display: inline-block;
  padding: 0 var(--space-3);
  border: 2px solid currentColor;
  border-radius: 999px;
  background: var(--color-surface);
  font-weight: 700;
  font-size: var(--text-sm);
  white-space: nowrap;
}
.pass { color: var(--color-pass); }
.fail { color: var(--color-fail); }
.facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: var(--space-3);
  margin: var(--space-3) 0 0;
}
.facts div { min-width: 0; }
.facts dt { color: var(--color-muted); font-size: var(--text-sm); }
.facts dd { margin: 0; font-weight: 600; }
.scroll {
  overflow-x: auto;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  margin-top: var(--space-3);
}
table { border-collapse: collapse; width: 100%; font-size: var(--text-sm); }
caption {
  text-align: left;
  padding: var(--space-2) var(--space-3);
  color: var(--color-muted);
}
th, td {
  text-align: left;
  vertical-align: top;
  padding: var(--space-2) var(--space-3);
  border-top: 1px solid var(--color-border);
  white-space: nowrap;
  overflow-wrap: normal;
}
th { background: var(--color-accent-soft); }
td.num, th.num { text-align: right; }
td.num { font-variant-numeric: tabular-nums; font-family: var(--font-mono); }
details { margin-top: var(--space-3); }
summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--color-accent);
  min-height: var(--control-height);
  display: flex;
  align-items: center;
}
code { font-family: var(--font-mono); font-size: var(--text-sm); }
@media (max-width: 30rem) {
  main, header > div, footer > div { padding: var(--space-3); }
  .facts { grid-template-columns: minmax(0, 1fr); }
  .card { padding: var(--space-3); }
  h1 { font-size: var(--text-lg); }
}
"""


@dataclass(frozen=True)
class Check:
    name: str
    table: str
    severity: str
    failed_rows: int
    sample_ids: tuple[str, ...]


@dataclass(frozen=True)
class Step:
    state: str
    ran: str
    seconds: str


@dataclass(frozen=True)
class RowCount:
    table: str
    landing: str
    silver: str


@dataclass(frozen=True)
class Preview:
    name: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    total: int


@dataclass(frozen=True)
class CostLine:
    name: str
    quantity: str
    unit: str
    cost: str


@dataclass(frozen=True)
class Report:
    batch_id: str
    status: str
    landing_status: str
    execution_name: str
    started_at: str
    finished_at: str
    seconds: str
    checks_run: int
    blocking: int
    warnings: int
    error: str
    planted: tuple[tuple[str, str], ...]
    checks: tuple[Check, ...]
    steps: tuple[Step, ...]
    row_counts: tuple[RowCount, ...]
    previews: tuple[Preview, ...]
    cost_label: str
    cost_lines: tuple[CostLine, ...]
    fixed_lines: tuple[CostLine, ...]
    run_total: str
    usage_notes: tuple[str, ...]
    api_calls: tuple[tuple[str, int], ...]


def clean(value: object) -> str:
    text = str(value)
    return "".join(
        "�" if unicodedata.category(char) in HIDDEN else char for char in text
    )


def e(value: object) -> str:
    return escape(clean(value), quote=True)


def _kind(value: object) -> str:
    return "num" if NUMBER.fullmatch(str(value)) else "txt"


def _cell(value: object) -> str:
    return f'<td class="{_kind(value)}">{e(value)}</td>'


def _head(index: int, name: str, rows: Sequence[Sequence[object]]) -> str:
    cells = [row[index] for row in rows if index < len(row) and str(row[index])]
    numeric = bool(cells) and all(_kind(cell) == "num" for cell in cells)
    kind = "num" if numeric else "txt"
    return f'<th scope="col" class="{kind}">{e(name)}</th>'


def table(caption: str, head: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    out = [
        f'<div class="scroll" role="region" tabindex="0" aria-label="{e(caption)}">',
        f"<table><caption>{e(caption)}</caption><thead><tr>",
    ]
    out += [_head(index, name, rows) for index, name in enumerate(head)]
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>" + "".join(_cell(value) for value in row) + "</tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def _fact(label: str, value: object) -> str:
    return f"<div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>"


def _result(report: Report) -> list[str]:
    kind = BADGES.get(report.status, "fail")
    out = [
        '<section class="card" aria-labelledby="result">',
        '<h2 id="result">Result</h2>',
        f'<p><span class="badge {kind}">{e(report.status)}</span></p>',
        '<dl class="facts">',
        _fact("Batch", report.batch_id),
        _fact("Landing check", report.landing_status),
        _fact("Execution name", report.execution_name),
        _fact("Started", report.started_at),
        _fact("Finished", report.finished_at),
        _fact("Seconds in the run report", report.seconds),
        _fact("Checks run", report.checks_run),
        _fact("Blocking checks", report.blocking),
        _fact("Warning checks", report.warnings),
        "</dl>",
    ]
    if report.error:
        out.append(f'<p class="note">Read error: {e(report.error)}</p>')
    out.append("</section>")
    return out


def _check_rows(checks: Sequence[Check]) -> list[list[object]]:
    return [
        [c.name, c.table, c.severity, c.failed_rows, ", ".join(c.sample_ids)]
        for c in checks
    ]


def _checks(report: Report) -> list[str]:
    head = ["Check", "Table", "Severity", "Failed rows", "Sample ids"]
    failed = [c for c in report.checks if c.failed_rows > 0]
    out = ['<h2 id="checks">Quality checks</h2>']
    if report.planted:
        rows = [[what, ids] for what, ids in report.planted]
        out.append(
            "<p>These errors were planted on purpose with a fixed seed. "
            "Each one must show up below with the same count.</p>"
        )
        out.append(table("Planted errors", ["Planted error", "Changed ids"], rows))
    if failed:
        out.append(table("Checks with failed rows", head, _check_rows(failed)))
    else:
        out.append('<p class="card">No check has a failed row.</p>')
    out.append(f"<details><summary>All {len(report.checks)} check results</summary>")
    out.append(table("All check results", head, _check_rows(report.checks)))
    out.append("</details>")
    return out


def _steps(report: Report) -> list[str]:
    rows = [
        [index + 1, step.state, step.ran, step.seconds]
        for index, step in enumerate(report.steps)
    ]
    head = ["Order", "State", "Ran locally as", "Seconds"]
    return [
        '<h2 id="path">State machine path</h2>',
        "<p>The states come from a walk of the real state machine file. "
        "Each Task ran as the Python function named in its row. "
        "Step Functions itself did not run.</p>",
        table("State machine path", head, rows),
    ]


def _rows(report: Report) -> list[str]:
    rows = [[r.table, r.landing, r.silver] for r in report.row_counts]
    head = ["Table", "Landing CSV rows", "Silver Parquet rows"]
    return ['<h2 id="rows">Row counts</h2>', table("Row counts per table", head, rows)]


def _previews(report: Report) -> list[str]:
    out = ['<h2 id="gold">Gold views</h2>']
    if not report.previews:
        out.append(
            '<p class="card">No gold view was built, because the batch was not '
            "loaded into silver.</p>"
        )
    for view in report.previews:
        caption = f"{view.name}: first {len(view.rows)} of {view.total} rows"
        out.append(f"<h3>{e(view.name)}</h3>")
        out.append(table(caption, view.columns, view.rows))
    return out


def _cost(report: Report) -> list[str]:
    head = ["Item", "Quantity", "Unit", "Cost in USD"]
    rows = [[c.name, c.quantity, c.unit, c.cost] for c in report.cost_lines]
    rows.append(["run total", "", "", report.run_total])
    fixed = [[c.name, c.quantity, c.unit, c.cost] for c in report.fixed_lines]
    out = [
        '<h2 id="cost">Cost estimate</h2>',
        f"<p>{e(report.cost_label)}</p>",
        table("Estimated cost of this run", head, rows),
        table("Fixed monthly items, not in the run total", head, fixed),
        '<div class="note"><p>Where the usage numbers come from:</p><ul>',
    ]
    out += [f"<li>{e(note)}</li>" for note in report.usage_notes]
    out.append("</ul></div>")
    calls = [[name, count] for name, count in report.api_calls]
    out.append('<h2 id="calls">S3 calls</h2>')
    out.append("<p>Calls made to moto S3 before the report step wrote its file.</p>")
    out.append(table("S3 calls by operation", ["Operation", "Calls"], calls))
    return out


def render(report: Report) -> str:
    parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>ledgerpipe local run report</title>",
        f"<style>\n{TOKENS}\n{STYLE}</style>",
        "</head>",
        "<body>",
        '<a class="skip" href="#main">Skip to the report</a>',
        "<header><div>",
        "<h1>ledgerpipe local run report</h1>",
        f'<p class="lead">{e(SYNTHETIC)} {e(LOCAL)}</p>',
        "</div></header>",
        '<main id="main" tabindex="-1">',
    ]
    parts += _result(report)
    parts += _checks(report)
    parts += _steps(report)
    parts += _rows(report)
    parts += _previews(report)
    parts += _cost(report)
    parts += [
        "</main>",
        "<footer><div>",
        f"<p>{e(SYNTHETIC)}</p>",
        f"<p>{e(DISCLAIMER)}</p>",
        f"<p>{e(LICENSE)}</p>",
        "</div></footer>",
        "</body>",
        "</html>",
    ]
    return "\n".join(parts) + "\n"
