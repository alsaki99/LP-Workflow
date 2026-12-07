"""The design system, enforced. These fail when the interface drifts from docs/UI.md."""

import re
from html.parser import HTMLParser

import pytest

from tests.conftest import ADMIN, ENGINEER2, MANAGER, ROOT, as_user

STATIC = ROOT / "cadence" / "web" / "static"
TEMPLATES = ROOT / "cadence" / "web" / "templates"


# ---- colour contrast, both themes --------------------------------------------------------


def luminance(hex_):
    h = hex_.lstrip("#")
    rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def themes():
    css = (STATIC / "tokens.css").read_text()
    root = re.search(r":root\s*{(.*?)}\s*@media", css, re.S).group(1)
    dark = re.search(r"prefers-color-scheme: dark\)\s*{\s*:root\s*{(.*?)}", css, re.S).group(1)
    grab = lambda block: dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", block))  # noqa: E731
    light = grab(root)
    return {"light": light, "dark": {**light, **grab(dark)}}


TEXT_PAIRS = [
    ("ink", "sheet"),
    ("ink", "page"),
    ("ink", "sheet-2"),
    ("ink", "locate-soft"),
    ("pencil", "sheet"),
    ("pencil", "page"),
    ("pencil", "sheet-2"),
    ("link", "sheet"),
    ("link", "page"),
    ("link", "sheet-2"),
    ("locate-text", "sheet"),
    ("locate-text", "page"),
    ("redline", "sheet"),
    ("redline", "page"),
    ("redline", "redline-soft"),
    ("ok", "ok-soft"),
    ("hold", "hold-soft"),
    ("on-ink", "ink"),
    ("on-primary", "primary"),
    ("select-ink", "select-bg"),
    ("rail-ink", "rail"),
    ("rail-muted", "rail"),
    ("rail-ink", "rail-current"),
    ("rail-accent", "rail-current"),
]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("fg,bg", TEXT_PAIRS)
def test_text_colours_meet_wcag_aa(theme, fg, bg):
    t = themes()[theme]
    assert contrast(t[fg], t[bg]) >= 4.5, f"{theme}: {fg} on {bg} is {contrast(t[fg], t[bg]):.2f}"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_control_borders_and_marks_meet_the_3_to_1_non_text_rule(theme):
    t = themes()[theme]
    for fg in ("rule-strong", "locate"):
        assert contrast(t[fg], t["sheet"]) >= 3.0, f"{theme}: {fg} on sheet"


# ---- the rules from the design brief ------------------------------------------------------


def test_stylesheet_follows_the_design_rules():
    css = (STATIC / "app.css").read_text() + (STATIC / "tokens.css").read_text()
    assert "text-transform" not in css, "no all-caps labels"
    assert "gradient" not in css, "no gradient washes"
    component_css = re.sub(r"@font-face\s*{.*?}", "", css, flags=re.S)
    assert all(
        value.strip() in {"var(--font)", "var(--font-data)"}
        for value in re.findall(r"font-family:([^;}]+)", component_css)
    ), "components use a shared font token"
    assert "monospace" not in css.lower() and "--mono" not in css, "no monospace labels"
    for url in re.findall(r"url\(([^)]+)\)", css):
        assert url.strip("\"'").startswith("/static/"), f"external asset: {url}"
    assert ":focus-visible" in css and "prefers-reduced-motion" in css
    assert "prefers-color-scheme: dark" in css


def test_copy_avoids_template_chrome():
    for p in TEMPLATES.rglob("*.html"):
        text = p.read_text()
        assert "·" not in text, f"{p.name}: middle-dot meta string"
        assert "→" not in text and "&rarr;" not in text, f"{p.name}: arrow appended to text"
        assert " — " not in text, f"{p.name}: spaced em dash"


def test_font_icons_and_licences_are_vendored():
    for name in (
        "atkinson-hyperlegible-next-latin-wght.woff2",
        "ibm-plex-sans-latin-wght-normal.woff2",
    ):
        font = STATIC / "fonts" / name
        assert font.read_bytes()[:4] == b"wOF2" and font.stat().st_size < 80_000
    for lic in ("atkinson-hyperlegible-next-OFL.txt", "ibm-plex-sans-OFL.txt", "lucide-ISC.txt"):
        assert (STATIC / "licenses" / lic).stat().st_size > 500
    assert "Atkinson Hyperlegible Next" in (STATIC / "THIRD_PARTY.md").read_text()
    sprite = (STATIC / "icons.svg").read_text()
    assert " style=" not in sprite and "<script" not in sprite
    defined = set(re.findall(r'<symbol id="i-([a-z0-9-]+)"', sprite))
    used = set()
    for p in TEMPLATES.rglob("*.html"):
        used |= set(re.findall(r"icon\('([a-z0-9-]+)'\)", p.read_text()))
        used |= set(
            re.findall(
                r"'(?:engineer|vendor|permitting|authority|on_hold|done|excluded|needs_look)': '([a-z0-9-]+)'",
                p.read_text(),
            )
        )
    assert used and used <= defined, f"icons used but not in the sprite: {used - defined}"


# ---- rendered pages -----------------------------------------------------------------------


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.headings, self.labels_for, self.fields, self.landmarks = [], set(), [], []
        self.title, self._in_title, self.lang, self.skip = "", False, None, False
        self.aria_labelled = set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "title":
            self._in_title = True
        if tag in ("h1", "h2", "h3", "h4"):
            self.headings.append(int(tag[1]))
        if tag == "label" and a.get("for"):
            self.labels_for.add(a["for"])
        if tag in ("input", "select", "textarea") and a.get("type") != "hidden":
            self.fields.append(a)
        if tag in ("main", "header", "footer"):
            self.landmarks.append(tag)
        if tag == "a" and a.get("href") == "#main":
            self.skip = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def parse(html):
    p = Page()
    p.feed(html)
    return p


def pages(client):
    return [
        (ENGINEER2, "/"),
        (ENGINEER2, "/?tab=waiting"),
        (MANAGER, "/manager"),
        (MANAGER, "/exceptions"),
        (MANAGER, "/lessons"),
        (ADMIN, "/admin/imports"),
    ]


def test_every_page_has_the_basics(client):
    for uid, url in pages(client):
        p = parse(as_user(client, uid).get(url).text)
        assert p.lang == "en" and p.title.strip().endswith("LP-Workflow"), url
        assert p.skip and p.landmarks.count("main") == 1, url
        assert (
            p.headings and p.headings[0] == 1 and p.headings.count(1) == 1
        ), f"{url}: {p.headings}"
        assert all(
            b - a <= 1 for a, b in zip(p.headings, p.headings[1:], strict=False)
        ), f"{url}: heading levels skip {p.headings}"


def test_every_form_field_has_a_label(client):
    for uid, url in pages(client):
        p = parse(as_user(client, uid).get(url).text)
        for f in p.fields:
            assert f.get("id") in p.labels_for or f.get("aria-label"), f"{url}: unlabelled {f}"


def test_scrollable_tables_are_keyboard_reachable(client):
    for uid, url in pages(client):
        html = as_user(client, uid).get(url).text
        for wrap in re.findall(r'<div class="table-wrap[^"]*"[^>]*>', html):
            assert (
                'tabindex="0"' in wrap and 'role="region"' in wrap and "aria-label=" in wrap
            ), f"{url}: {wrap}"


def test_page_is_usable_without_scripts(client):
    html = as_user(client, ENGINEER2).get("/").text
    assert (
        '<button class="btn btn-primary" type="submit">Apply filters</button>' in html
    )  # no JS needed
    assert re.search(
        r'<details class="filter-fold" open', html
    )  # open by default; JS folds it on phones
    assert html.count("<h1") == 1


def test_stale_rows_are_marked_with_words_not_only_colour(client):
    html = as_user(client, MANAGER).get("/?stale=only&court=engineer").text
    assert html.count("row-stale") > 0 or "No items" in html
    if "row-stale" in html:
        assert 'class="stale-tag"' in html and ">Late<" in html.replace("</svg>", "")


def test_job_ids_show_their_structure(client):
    html = as_user(client, ENGINEER2).get("/").text
    assert re.search(
        r'<span class="jid-m">MKT\w+</span><span class="jid-r">\.<wbr>A\d{2}\.<wbr>\d{3}\.<wbr>\d{4}\.<wbr>[A-Z]+</span>',
        html,
    )


def test_wording_filters():
    from cadence.web.app import _heat, _jid, _meter, _permit, _sentence

    assert _sentence("Engineering in Progress") == "Engineering in progress"
    assert (
        _permit("Permit Rejected") == "permit rejected"
        and _permit("Not Started") == "permit not started"
    )
    assert _jid("MKTA1.A01.001.0001.A#12") == {
        "market": "MKTA1",
        "rest": ".A01.001.0001.A",
        "parts": ["A01", "001", "0001", "A"],
        "dup": "12",
    }
    assert _jid("BROKEN") == {"market": "BROKEN", "rest": "", "parts": [], "dup": ""}
    assert (
        _meter(7, 14) == 50.0
        and _meter(30, 14) == 100.0
        and _meter(None, 14) == 0.0
        and _meter(3, None) == 0.0
    )
    assert [_heat(n, 100) for n in (0, 10, 30, 60, 90)] == ["zero", "h1", "h2", "h3", "h4"]


def test_phone_rules_are_not_overridden_by_later_desktop_rules():
    """A later rule beats an earlier one of equal weight. These two bugs shipped once: the Filters
    button was hidden on phones, and the Find box was not full width."""
    css = (STATIC / "app.css").read_text()
    assert "@media (min-width: 721px) { details.filter-fold > summary { display: none; } }" in css
    assert (
        css.count("details.filter-fold > summary { display: none; }") == 1
    )  # only inside the min-width query
    assert ".findbox input { width: 100%; min-width: 0;" in css
    assert ".findbox { flex: 1; width: auto; }" in css


def test_job_ids_break_at_the_dots_not_in_the_middle_of_a_part(client):
    html = as_user(client, ENGINEER2).get("/").text
    assert "<wbr>" in html and not re.search(
        r"<wbr>[A-Z0-9]*<wbr>[A-Z0-9]*<wbr>[A-Z0-9]*<wbr>[A-Z0-9]*<wbr>", html
    )
