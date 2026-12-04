# Interface and design system

How the interface is designed, what it is built with, and how to keep it good. Read this before changing
anything under `cadence/web/templates/` or `cadence/web/static/`.

## The brief

* **Subject:** outside-plant fiber engineering: contractor plan sets, redlines, permits, authorities.
* **Audience:** engineers who scan a list, oldest first, many times a day; managers asking where work is
  stuck; permitting staff.
* **Primary job:** answer "what is waiting on me, oldest first, and why?" without making anyone think.

## Direction: a plan set on a drafting table

The look comes from the work, not from a template.

| Choice | Value | Why |
|---|---|---|
| Surfaces | cool grey "table" `#eceeeb`, white "sheet" | Plan sheets are white; the grey keeps long sessions calm |
| Ink | `#16202a` text, `#4a5662` secondary | High contrast; every pair is tested (see below) |
| Accent | locate-paint orange `#f26a1b` (text `#a43a00`) | Orange is the colour used to mark telecom lines on the ground. Used only for the current stage, the active tab and the brand mark |
| Alarm | redline red `#b9232a` | Redlines are how engineers mark problems on drawings. Used only for "stale" and errors |
| Type | Atkinson Hyperlegible Next, one family | Built so similar characters stay distinct. Its slashed zero keeps `A09` apart from `AO9`, which matters in job IDs |
| Shape | 3px on data, 6px on controls, pills only on small tags | Square where it holds data; no shadows, no gradients |

**The one bold element is the route:** the swimlane drawn as a line with six stops (`cadence/rules/stages.py`).
On the Team page it carries the counts; on a job it marks "Here now". Everything else stays quiet.

Other structure that carries information, not decoration:

* **Job IDs show their parts.** The market leads in bold; the rest recedes.
* **The title block** on a job page is a drawing title block: labelled cells in a heavy frame.
* **Revisions** is a real revision table, numbered because the history really is a sequence.
* **Age meter** shows time waited against the stale threshold, and "Stale" is also a word, not only a colour.

## Rules for contributors (tests enforce most of these)

1. All colour, type and shape values live in `static/tokens.css`. Components use variables only.
2. No all-caps labels, gradients, monospace labels, drop shadows or decorative cards.
3. Sentence case. Plain verbs. No "A · B · C" strings, no arrows appended to text, no spaced em dashes.
4. A button says exactly what it does ("Apply filters", "Save tag", "Import file"). Errors say what happened
   and how to fix it, and never apologise. Empty states say what to do next.
5. Colour is never the only signal. Stale shows a word; courts show a glyph and a word.
6. One page heading (`h1`), no skipped heading levels, every form field has a label, every scrollable
   table is keyboard-reachable and named.
7. Motion: one line-draw on the route when a page loads, nothing else automatic. Respect
   `prefers-reduced-motion`.
8. The page must work without JavaScript. `static/app.js` only adds keyboard shortcuts, the density toggle,
   copy-to-clipboard and auto-applying filters.
9. Nothing external: fonts, icons and scripts are vendored (`static/THIRD_PARTY.md`). The
   Content-Security-Policy allows `'self'` only, so inline `style`, `<style>` and inline scripts are blocked.

## Components

`templates/_macros.html` holds the shared pieces: `icon`, `jid` (job ID), `age` (meter), `court`, `pager`,
`route`. Pages are in `templates/`. Sticky table headers are only used on the long list at desktop widths
(a sticky header inside a scrolling wrapper sticks to the wrapper, not the page). On phones the list becomes
stacked entries instead of a sideways-scrolling table.

Recording forms on the job page are `.act-card` blocks in an `.act-grid` (one form per decision, forecast or note),
each with its own labelled reason list and a plain submit button. Re-engineering stages show as `.esc-stages`.
Below 1440 px the main navigation takes its own row under the brand, Find and the person's name; on phones the
links wrap instead of scrolling out of sight.

Keyboard: `j` / `k` move through the list, `o` opens a job, `/` searches, `?` lists the shortcuts.

## Changing the look, or adopting a company brand

Edit `static/tokens.css` only: palette, `--font`, radii. If the brand needs a different typeface, vendor the
`.woff2` into `static/fonts/`, add its licence under `static/licenses/`, update `THIRD_PARTY.md`, and keep
`font-display: swap`. Then run `make check` and `make ui-audit`. The contrast tests will tell you immediately
if a new palette fails WCAG AA.

## Checking it

| Check | How | What it covers |
|---|---|---|
| `make check` | lint, format and the full pytest suite | Contrast of every colour pair in both themes, design rules above, labels, headings, vendored assets, no inline code |
| `make journeys` | `scripts/user_journeys.py` (Playwright) | 25 scripted steps as an engineer, a manager and a phone user: filters, previous/next, Back, Find, CSV downloads |
| `make brute-force` | `scripts/brute_force.py` | Crawls every link as five roles and tries odd input everywhere (see `docs/WORKFLOWS.md`) |
| `make ui-audit` | `scripts/ui_audit.py` (Playwright, axe-core) | Screenshots of every page in light and dark at 1280, 768 and 390 px; axe accessibility scan; sideways scrolling; font loading; console and CSP errors |

One-time setup for the audit: `pip install -r requirements-ui.txt && playwright install chromium`, node/npm on the
path, the app running with demo data (`bash scripts/demo.sh`, then `make run`). Reports go to `ui-report/`
(git-ignored); look at the screenshots, not only the numbers.

Last result: 0 axe findings at any severity across 40 page and view combinations; no sideways scrolling; no
console errors; the font loads on every page.

## Skills and tools found for this work

Searched the available catalog; none of these could be used in the session that built this because they are
not enabled in it. Enabling them helps the next round of design work:

* **audit-suite** (plugin): design, UX, frontend and accessibility "lenses", web design guidelines. Best fit
  for reviewing this UI against a checklist.
* **Design** (plugin): critique, design-system management, UX writing, accessibility audits.
* **ui-consistency** and **frontend-design** (plugins): keep new pages consistent with the existing ones.
* **A company brand-standards skill** is available in the organization's catalog (palette, typography,
  iconography for HTML pages and dashboards). The interface was built without it. If the owning
  organization wants LP-Workflow on-brand, enable it and apply it through `tokens.css`.

Used in this build: the built-in `frontend-design` skill (design process and self-critique), Playwright
(screenshots), axe-core (accessibility), `fontTools` (to confirm the font has tabular numerals), and npm
(to vendor the font and icons).

## Checked in the second pass

Keyboard-only walk (skip link first, 34 tab stops all with a visible focus ring, shortcuts dialog traps and restores
focus), the accessibility tree read as a screen reader receives it, print layout, slow-network loading, and every CSS
feature against Firefox, Safari 15+ and iOS support data. Fixes are listed in `docs/WORKFLOWS.md`.

## Known gaps

* Not tested with real screen readers (NVDA, VoiceOver); axe, the accessibility tree and a keyboard-only walk only.
* Chromium, Firefox and WebKit journeys and audits passed in the [4 Dec 2026 CI run](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150). NVDA and VoiceOver review remains open.
* No visual-regression baseline: screenshots are generated for people to read, not compared automatically.
* Dark mode follows the operating system; there is no manual toggle.
* English only; the font is vendored for Latin characters only.
* Mobile is a read-and-navigate layout. Uploading files and tagging lessons on a phone is untested.
* The email digest uses inline styles (email clients require it) and has not been restyled with the route.

## Charts (Team performance)

Drawn as SVG on the server (`cadence/web/charts.py`, macro in `templates/performance.html`): one y axis, 2px lines,
8px markers, a legend plus end labels (nudged apart so they never overlap), a hover title on every point with a
larger invisible hit target, and a "Show the numbers" table under each chart. Colours are `--series-1` to
`--series-4` in `tokens.css` (blue, aqua, violet, amber), checked with the data-viz validator against the sheet
colour in both themes; orange and red stay reserved for "current stage" and "late". Two charts per row on wide
screens, one on phones, where a chart scrolls inside its own card rather than shrinking its text.
