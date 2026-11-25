import dataclasses
import re
from html.parser import HTMLParser

from hypothesis import given, settings
from hypothesis import strategies as st

from demo_helpers import ROOT, report, sample

VOID = ("meta",)
FORBIDDEN = ("script", "link", "img", "iframe", "object", "embed", "form", "base")


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attrs = []
        self.texts = []
        self.open = []
        self.closed_wrong = 0

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, tuple(sorted(name for name, _ in attrs))))
        self.attrs += [(tag, name, value) for name, value in attrs]
        if tag not in VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.closed_wrong += 1

    def handle_data(self, data):
        self.texts.append(data)


def parse(text):
    page = Page()
    page.feed(text)
    page.close()
    return page


def count(page, tag):
    return sum(1 for name, _ in page.tags if name == tag)


def values(page, wanted):
    return [value for _, name, value in page.attrs if name == wanted]


def test_same_input_gives_the_same_bytes():
    assert report.render(sample()) == report.render(sample())
    assert report.render(sample()).endswith("</html>\n")


def test_page_basics():
    text = report.render(sample())
    page = parse(text)
    assert text.startswith('<!doctype html>\n<html lang="en">')
    assert count(page, "h1") == 1
    assert count(page, "main") == 1
    assert page.closed_wrong == 0
    assert page.open == []
    assert ("meta", "name", "viewport") in page.attrs
    assert values(page, "href") == ["#main"]
    assert values(page, "id").count("main") == 1
    assert page.tags.index(("a", ("class", "href"))) < page.tags.index(("h1", ()))


def test_page_needs_nothing_from_outside():
    text = report.render(sample())
    page = parse(text)
    for tag in FORBIDDEN:
        assert count(page, tag) == 0
    for _, name, value in page.attrs:
        assert name not in ("src", "srcset", "style")
        assert not name.startswith("on")
        assert "http" not in value
    style = report.TOKENS + report.STYLE
    assert "url(" not in style
    assert "@import" not in style
    assert "@font-face" not in style


def test_notices_are_on_the_page_and_match_the_readme():
    text = " ".join(parse(report.render(sample())).texts)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    spec = (ROOT / "docs" / "spec.md").read_text(encoding="utf-8")
    assert "synthetic data" in text
    for notice in (report.DISCLAIMER, report.LICENSE):
        assert notice in text
        assert notice in readme
        assert notice in spec
    assert "never run on a real AWS account" in text


def test_scroll_regions_are_labeled_and_focusable():
    page = parse(report.render(sample(planted=(("bad period", "JL-1"),))))
    regions = [
        attrs for tag, attrs in page.tags if "tabindex" in attrs and tag == "div"
    ]
    assert len(regions) == count(page, "table") == 9
    for attrs in regions:
        assert attrs == ("aria-label", "class", "role", "tabindex")
    labels = values(page, "aria-label")
    assert len(set(labels)) == len(labels) == 9
    assert all(label.strip() for label in labels)
    assert values(page, "role") == ["region"] * 9
    assert values(page, "tabindex") == ["-1"] + ["0"] * 9
    assert count(page, "caption") == 9


def test_hand_written_cells():
    text = report.render(sample())
    assert '<td class="txt">entry_balanced</td>' in text
    assert '<td class="num">2</td><td class="txt">JE-1</td>' in text
    assert '<th scope="col" class="num">Failed rows</th>' in text
    assert '<th scope="col" class="txt">Check</th>' in text
    assert '<span class="badge pass">succeeded</span>' in text
    assert "<summary>All 2 check results</summary>" in text
    assert "<caption>dim_account: first 1 of 11 rows</caption>" in text
    assert '<td class="txt">run total</td><td class="txt"></td>' in text
    assert '<td class="num">0.0010000000</td></tr>' in text
    assert "<dt>Blocking checks</dt><dd>1</dd>" in text
    assert '<td class="txt">PutObject</td><td class="num">28</td>' in text


def failed_rows(text):
    start = text.index("<caption>Checks with failed rows</caption>")
    body = text[start : text.index("</tbody>", start)].split("<tbody>", 1)[1]
    return re.findall(r"<tr>(.*?)</tr>", body)


def test_failed_rows_table_lists_only_failed_checks():
    text = report.render(sample())
    assert failed_rows(text) == [
        '<td class="txt">entry_balanced</td><td class="txt">journal_lines</td>'
        '<td class="txt">error</td><td class="num">2</td><td class="txt">JE-1</td>'
    ]
    assert "No check has a failed row." not in text


def test_failed_rows_table_keeps_a_single_failed_row_in_order():
    checks = (
        report.Check("period_format", "journal_lines", "error", 1, ("JL-9",)),
        report.Check("entry_balanced", "journal_lines", "error", 0, ()),
        report.Check("duplicate_payment", "ap_payments", "warn", 3, ("P-1", "P-2")),
    )
    text = report.render(sample(checks=checks))
    assert failed_rows(text) == [
        '<td class="txt">period_format</td><td class="txt">journal_lines</td>'
        '<td class="txt">error</td><td class="num">1</td><td class="txt">JL-9</td>',
        '<td class="txt">duplicate_payment</td><td class="txt">ap_payments</td>'
        '<td class="txt">warn</td><td class="num">3</td>'
        '<td class="txt">P-1, P-2</td>',
    ]


def test_no_failed_check_is_said_in_words():
    passing = (report.Check("entry_balanced", "journal_lines", "error", 0, ()),)
    text = report.render(sample(checks=passing))
    assert "No check has a failed row." in text
    assert "Checks with failed rows" not in text


def test_other_statuses_get_the_fail_badge():
    for status in ("rejected", "failed", "something else"):
        text = report.render(sample(status=status))
        assert f'<span class="badge fail">{status}</span>' in text


def test_read_error_and_planted_rows_show_only_when_present():
    plain = report.render(sample())
    assert "Read error" not in plain
    assert "Planted errors" not in plain
    text = report.render(
        sample(error="journal_lines: bad header", planted=(("bad period", "JL-9"),))
    )
    assert '<p class="note">Read error: journal_lines: bad header</p>' in text
    assert '<td class="txt">bad period</td><td class="txt">JL-9</td>' in text


def test_no_previews_is_said_in_words():
    text = report.render(sample(previews=()))
    assert "No gold view was built" in text
    assert "No gold view was built" not in report.render(sample())


def test_header_of_an_empty_or_mixed_column_is_text():
    empty = report.table("t", ["a"], [])
    mixed = report.table("t", ["a", "b"], [["1", "x"], ["x"], ["", "2"]])
    assert '<th scope="col" class="txt">a</th>' in empty
    assert '<th scope="col" class="txt">a</th>' in mixed
    assert '<th scope="col" class="txt">b</th>' in mixed
    assert '<th scope="col" class="num">a</th>' in report.table("t", ["a"], [["-1.5"]])


def test_only_ascii_digits_count_as_numbers():
    text = report.table("t", ["a"], [["٣"], ["1e3"], ["1."], ["12"]])
    assert text.count('class="num"') == 1
    assert '<td class="num">12</td>' in text


def test_markup_and_hidden_characters_are_made_harmless():
    assert (
        report.e("<b a=\"1\" c='2'>&")
        == "&lt;b a=&quot;1&quot; c=&#x27;2&#x27;&gt;&amp;"
    )
    assert report.clean("a‮b\x00c\nd​") == "a�b�c�d�"
    assert report.clean("plain text, 1 < 2") == "plain text, 1 < 2"


def test_every_style_variable_is_a_copied_token():
    defined = set(re.findall(r"(--[a-z0-9-]+):", report.TOKENS))
    used = set(re.findall(r"var\((--[a-z0-9-]+)\)", report.STYLE))
    assert used
    assert used <= defined
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", report.STYLE)
    assert report.TOKENS.count(":root {") == 2
    assert "prefers-color-scheme: dark" in report.TOKENS


TEXT = st.text(max_size=12)
NAMES = st.tuples(TEXT, TEXT)
COUNT = st.integers(min_value=0, max_value=3)
CHECKS = st.builds(
    report.Check, TEXT, TEXT, TEXT, COUNT, st.lists(TEXT, max_size=2).map(tuple)
)
ROWS = st.lists(st.lists(TEXT, max_size=3).map(tuple), max_size=2).map(tuple)
REPORTS = st.builds(
    report.Report,
    batch_id=TEXT,
    status=TEXT,
    landing_status=TEXT,
    execution_name=TEXT,
    started_at=TEXT,
    finished_at=TEXT,
    seconds=TEXT,
    checks_run=COUNT,
    blocking=COUNT,
    warnings=COUNT,
    error=TEXT,
    planted=st.lists(NAMES, max_size=2).map(tuple),
    checks=st.lists(CHECKS, max_size=3).map(tuple),
    steps=st.lists(st.builds(report.Step, TEXT, TEXT, TEXT), max_size=2).map(tuple),
    row_counts=st.lists(st.builds(report.RowCount, TEXT, TEXT, TEXT), max_size=2).map(
        tuple
    ),
    previews=st.lists(
        st.builds(
            report.Preview, TEXT, st.lists(TEXT, max_size=3).map(tuple), ROWS, COUNT
        ),
        max_size=2,
    ).map(tuple),
    cost_label=TEXT,
    cost_lines=st.lists(
        st.builds(report.CostLine, TEXT, TEXT, TEXT, TEXT), max_size=2
    ).map(tuple),
    fixed_lines=st.lists(
        st.builds(report.CostLine, TEXT, TEXT, TEXT, TEXT), max_size=2
    ).map(tuple),
    run_total=TEXT,
    usage_notes=st.lists(TEXT, max_size=2).map(tuple),
    api_calls=st.lists(st.tuples(TEXT, COUNT), max_size=2).map(tuple),
)


def blank(value):
    if isinstance(value, str):
        return "x" if value else ""
    if isinstance(value, tuple):
        return tuple(blank(item) for item in value)
    if dataclasses.is_dataclass(value):
        fields = dataclasses.fields(value)
        return type(value)(**{f.name: blank(getattr(value, f.name)) for f in fields})
    return value


def strings(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, tuple):
        return [text for item in value for text in strings(item)]
    if dataclasses.is_dataclass(value):
        fields = dataclasses.fields(value)
        return [text for f in fields for text in strings(getattr(value, f.name))]
    return []


def test_blank_and_strings_helpers_reach_nested_values():
    made = sample()
    assert "Operating Cash" in strings(made)
    assert "JE-1" in strings(made)
    assert "Operating Cash" not in strings(blank(made))
    assert blank(made).error == ""
    assert blank(made).checks[0].failed_rows == 2
    assert blank(made).previews[0].rows == (("x", "x"),)


@settings(max_examples=300)
@given(made=REPORTS)
def test_arbitrary_text_never_becomes_markup(made):
    page = parse(report.render(made))
    plain = parse(report.render(blank(made)))
    assert page.tags == plain.tags
    assert page.closed_wrong == 0
    assert page.open == []
    assert values(page, "href") == ["#main"]
    seen = page.texts + [value for _, _, value in page.attrs]
    for text in strings(made):
        wanted = report.clean(text)
        assert any(wanted in chunk for chunk in seen)


def test_a_hostile_value_is_shown_as_text():
    bad = "</td><script>alert(1)</script><img src=x onerror=y>"
    made = sample(batch_id=bad, error=bad, planted=((bad, bad),))
    text = report.render(made)
    page = parse(text)
    assert "<script" not in text
    assert count(page, "img") == 0
    assert page.tags == parse(report.render(blank(made))).tags
    assert bad in page.texts


def test_phone_breakpoint_narrows_padding_and_stacks_facts():
    pattern = r"@media \(max-width: (\d+)rem\) \{\n(.*?)\n\}\n"
    match = re.search(pattern, report.STYLE, re.S)
    assert match is not None
    assert match.group(1) == "30"
    rules = match.group(2)
    assert "padding: var(--space-3)" in rules
    assert "grid-template-columns: minmax(0, 1fr)" in rules
