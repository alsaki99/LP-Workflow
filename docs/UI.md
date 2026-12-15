# Interface and design system

LP Workflow serves the engineering, permitting, vendor, manager and administration teams that move outside-plant fiber projects forward. Each screen should make it clear what needs attention, who owns the next handoff and where to take action.

## Layout

- The demo starts with one shared sign-in. The workspace page offers AI analysis and LP Workflow, and the Workflow role picker explains what each persona can do.
- Signed-in pages group links under Work, Oversight and Resources as appropriate to the role. Search and Switch role stay together in the header. On smaller screens the menu sits beside the active role name. Navigation stays available without JavaScript.
- The work list starts with list search and the late count, which opens overdue jobs in the current list. Apply changes from the Filters panel together. Each filter chip can be removed individually. List options holds CSV, JSON and row density. Project names lead the desktop table and stacked phone cards.
- Job details start with the project name and current handoff. Under **Move this job**, open an available action to see the resulting status and who gets the job, then confirm. Notes and forecasts have their own section. The seven-stop route shows progress and ownership. Manager views put exceptions and overdue queues first, then show the route and workload.
- Admin One opens Imports directly, where practice controls sit alongside import history. The active and completed practice states have distinct instructions.

## Filters and CSV downloads

Find a job lists every record available to the signed-in role, including completed and on-hold work. It shares advanced filters with the work list. The work list keeps **Download CSV** in **List options**. Find a job and the other data pages show a download beside their report or search controls.

Engineers can open **My list → My Completed Work** to see their recorded approvals and send-backs. The date range uses the decision date in Eastern time. Totals include all filtered reviews and show the distinct number of jobs separately. The CSV contains the same filtered reviews across pages.

Managers and admins can open **Team → Completed Work** to see reviews from the engineer directory. Filter by engineer and decision date, then download the review rows or open **Totals by engineer** to download the summary. The engineer summary includes people with zero matching reviews.

CSV files contain every matching result across pages. Team, Performance, Markets, To-do, and job detail use a **Section** column for related tables. On a job, **History and CSV** filters revisions, activity and related rows by date, section or text. The file also includes the job overview. Light Plan update files retain their existing column layout and take the current Team market when opened from a filtered dashboard.

## Visual system

Shared colors, typography, radii and transitions are defined in [tokens.css](../cadence/web/static/tokens.css). Components use those tokens for both themes.

| Element | Treatment |
|---|---|
| Navigation | Ink navy with a visible current page and high-contrast labels |
| Data surfaces | Slate canvas and a lighter sheet for tables, controls and forms |
| Actions | Steel blue for the primary control, with a visible focus outline |
| Status | Amber for the current stage, rose for late or invalid, and green for completed. Pair color with a label or icon. |
| Type | IBM Plex Sans for the interface and Atkinson Hyperlegible Next for job IDs. Both fonts are served locally. |
| Motion | Short changes on hover and focus, plus a content crossfade during supported same-origin page transitions. Reduced motion disables both the crossfade and decorative animation. |

Use sentence case, plain action labels and meaningful headings. Give form fields accessible names and make scrollable tables keyboard-reachable. Keep the primary task visible at each screen size. Vendored assets and license details live in [THIRD_PARTY.md](../cadence/web/static/THIRD_PARTY.md). The content security policy allows local stylesheet and script files.

The shared macros in `templates/_macros.html` render job IDs, ownership, age, pagination and the route. On the queue, **j** and **k** move through jobs, **o** opens a job, **/** opens search and **?** lists shortcuts.

## Design references

- Establish a domain-specific type and color system and keep the main task prominent. [Anthropic frontend design skill](https://github.com/anthropics/skills/tree/main/skills/frontend-design)
- Keep interactive controls predictable, motion short and keyboard focus visible. [Vercel Web Interface Guidelines](https://vercel.com/design/guidelines)
- Keep status and comparisons legible when data gets dense. [U.S. Web Design System tables](https://designsystem.digital.gov/components/table/)
- Honor the operating system motion preference. [W3C guidance on animation from interactions](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html)

## Sign-in photograph

The sign-in photo was generated with the built-in ImageGen tool and optimized to [corridor-twilight.webp](../cadence/web/static/corridor-twilight.webp). It depicts a fictional infrastructure corridor.

<details>
<summary>Image generation prompt</summary>

> Use case: photorealistic-natural. Asset: an original editorial architectural photograph for the vertical, full-height image panel of an enterprise outside-plant fiber operations dashboard sign-in. Compose a 2:3 portrait image. Aerial drone perspective above an American urban telecom right-of-way at early blue hour: a strong straight service corridor and parallel rail lines run from the lower left toward the upper right into an understated mid-rise city. Dark blue roofs, clean road and utility geometry, occasional warm sodium lights and tiny ordinary moving vehicles. Real documentary infrastructure photography, believable construction and perspective, visible material texture, subtle atmospheric haze, not a rendering. Mostly ink blue, steel, asphalt, and white with sparse copper-amber practical lights. Keep the central and lower right slightly darker and uncluttered enough for a small white caption in the application, but do not put text, marks, labels, borders, graphics, maps, logos, silhouettes of people, or UI elements in the image. The image should still look intentional when crops remove up to 10 percent from the edges.

</details>

## Verification

| Command | Coverage |
|---|---|
| `make check` | Linting, format, pytest, shared design tokens, contrast pairs, labels, headings and local assets |
| `make journeys` | Playwright workflows for queues, job actions, manager navigation, mobile views and downloads |
| `make brute-force` | Existing development-fixture checks for role access, links and form validation |
| `make ui-audit` | Screenshots and axe scans at desktop, tablet and phone widths, including dark mode, font loading and horizontal overflow |

To run the browser checks locally, install `requirements-ui.txt` and Playwright browsers, start the app with demo data and see [the walkthrough](WORKFLOWS.md). Automated scans complement a keyboard and screen reader review. The interface follows the device’s color preference.

## Charts (Team performance)

Charts are rendered as SVG on the server by `cadence/web/charts.py`. Each chart uses one vertical axis, a legend, end labels, a hover title on each data point and a “Show the numbers” table. The four data series share `--series-1` through `--series-4` from the theme. Charts appear two per row on wide screens and one per row on phones, where a chart can scroll within its own card.
