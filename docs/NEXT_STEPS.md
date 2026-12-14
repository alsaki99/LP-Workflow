# Next steps

For whoever continues this (a person or an AI). Read `AGENTS.md` first.

## 0. Repository bootstrap

The private GitHub repository is `alsaki99/LP-Workflow`. The latest `main` commit, `22f058d`, passed all six
GitHub Actions jobs on 4 Dec 2026 ([run 47376335652](https://github.com/alsaki99/LP-Workflow/actions/runs/47376335652)),
including SQLite, Postgres 16, Docker, and Chromium, Firefox and WebKit journeys. This covers the CI image
smoke check and synthetic browser paths; it does not validate company hosting or real Light Plan data.
Enable secret scanning and branch protection in GitHub if the owner wants those controls.

**The current plan is `docs/PLAN.md`** (changes agreed in the December 2026 review, in phases).

For the latest list of findings that need a decision, including dependency advisories, see `docs/AUDIT.md`.
`docs/Cadence_user_stories_review.xlsx` records 27 decisions (D1 to D27). Agreed answers are summarized in
`docs/QUESTIONS.md`; the remaining questions and active rules are maintained there and in `config/`.

## 1. Needs a person with the real export (blocks everything below)

* Run the four review gates in `docs/PROGRESS.md`. Start with `cadence reconcile` against the daily
  report. Expect real data to show statuses, formats and duplicate patterns the generator does not.
* Get answers to the remaining questions in `docs/QUESTIONS.md`, then encode them in `config/` (not in code):
  real market codes, the market-to-engineer map, digest time, and whether the export is the full table.
* Start archiving the daily export now; history only exists from the first import.

## 2. Highest-value engineering work, in order

1. **Real sign-in (SSO).** Blocks any use beyond one person's laptop, and the decision log is only an
   official record once it names real people. Implement an `AuthProvider`
   (probably OpenID Connect against the company's identity provider; ask IT which), map the signed-in
   email to `users.yaml`, allow `CADENCE_AUTH_MODE=sso` in `web/app.py:check_startup`, and add tests.
   Remove the dev login from any production configuration. Needs IT input.
2. ~~Upgrade the pinned web dependencies~~ **Done 2 Dec 2026** (`pip-audit` clean). fastapi is held at
   0.141.1 because later releases pull in a telemetry library (`docs/DECISIONS.md`). Re-run `pip-audit`
   before any release.
3. **Hosting and the container.** CI builds and smoke-checks the image. Deploy it to the container host IT
   approves, then validate persistent storage for SQLite (or use managed Postgres, below) and scheduled jobs
   for `import-latest` and `digest run`.
4. **Scheduled data access.** Today an admin uploads files. Agree with the team that produces the export
   how a file reaches `data/incoming/` automatically. The digest is only as fresh as this.
5. **Email.** `FileBackend` and `SmtpBackend` exist. Add a Microsoft Graph backend if SMTP relay is not
   available (`EmailBackend` protocol; there is a fake-SMTP test to copy).
6. **Managed Postgres validation.** The project has a Postgres 16 test suite and CI job. Validate the
   approved hosted version, TLS, connection limits, backups, and restore procedure before use.
7. **Tighten the reconcile report** once the real daily report's logic is known; the buckets are
   approximations (`reports/reconcile.py`).

## 3. Features the brief deliberately left for later

Each has a seam already; none should need changes to the rule engine or UI.

* **Mailbox intake.** The swimlanes show vendor plans arriving by email, which is invisible to an
  export-driven queue. A new source can add events with `source="mailbox"`. Needs approved AI/mail
  tooling and a decision about the shared inbox; do not build before the team agrees.
* **Lessons learned.** v0 captures and tags rejection reasons (no AI). Later: summarising or clustering
  the free-text notes, **only with company-approved tools**.
* **LP write-back.** Decided (December 2026): LP-Workflow keeps its own decision log and produces the Light
  Plan update file (built). The bot that applies it is planned in `docs/LP_BOT.md`.
* ~~Redline due dates / vendor return clocks~~ (built: 2 business days, vendor forecasts).
  **SharePoint links and folder creation**, **a manager digest**, deeper **permitting workflows**.

## 3b. Interface follow-ups

* Enable the design-review plugins found in the catalog (see `docs/UI.md`) and run their lenses on these pages.
* Test with a real screen reader and with keyboard only; axe cannot judge reading order or announcements.
* Show the list page to two engineers and ask whether the oldest item is obvious; adjust from that, not from taste.
* Decide whether LP-Workflow should adopt company brand colours and type (`static/tokens.css` is the only file to change).
* Restyle the email digest to match (inline styles; test in the company's mail client).
* Add a visual-regression baseline if the team wants automatic screenshot comparison in CI.

## 3d. First things to run on GitHub

1. `cadence profile` and `cadence reconcile` on a real export (a person, on their own machine).
2. A real sign-in provider (section 2, item 1) before any shared use.
3. Validate the CI-tested Docker image and Postgres setup on the company-approved host.

The Vercel director preview is a separate, public synthetic demo (see `docs/VERCEL_DEMO.md`). It is not
the company deployment and does not replace SSO or persistent storage.

## 3c. Workflow follow-ups

* The scripted journeys and audits passed in Chromium, Firefox, and WebKit in the [4 Dec Actions run](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150).
* Test with NVDA or VoiceOver; automated accessibility checks do not replace screen-reader review.
* Ask engineers and managers to use the synthetic demo and report where queue ordering or filters are unclear.

## 4. Known gaps and rough edges

Be honest about these in reviews; none is hidden.

* **Never run against real data.** All tests and demos are synthetic.
* **Docker image:** CI built the runtime and test targets, ran the test suite in the test image, and smoke-checked
  the runtime image on 4 Dec 2026. The company-approved host, storage, secrets and scheduling are not validated.
* **Postgres:** the whole suite passes on Postgres 16 and CI has a Postgres job. Not yet run against a managed or
  company-hosted Postgres (version, TLS, connection limits).
* **Visual and accessibility review:** list, item and Team pages reviewed by eye in light and dark at three widths;
  accessibility tree and keyboard-only walk checked. Chromium, Firefox and WebKit passed in CI, but NVDA and
  VoiceOver review remains open.
* **Load:** tested to 50,000 rows and with parallel processes. Not tested with many simultaneous people on one worker.
* **Per-process cache:** each web worker rebuilds its own in-memory view (about 850 MB at 50,000 jobs); tested with three
  workers noticing imports made by other processes.
* **There is no company sign-in.** Local dev login and the hosted synthetic role demo are not authentication (see `docs/RUNBOOK.md` section 1).
* **R13A is an assumption** from the swimlanes (that `as_builts_received` marks GDB receipt); delete it
  if the team says otherwise.
* **"Engineering in Progress" spans several swimlane steps** and cannot be split from the export.
* **The CSV/XLSX adapters** are tested with files the test suite writes, not real exports from the source
  system.
