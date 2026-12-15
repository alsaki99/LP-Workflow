# Hosted director demo

The Vercel entry point is the root `app.py`. It runs only when configured for the isolated synthetic
demo, so the hosted URL cannot fall back to the passwordless development login or a persistent database.

## Vercel environment variables

Set these for Production and any Preview environment you intend to share:

```text
CADENCE_ENV=production
CADENCE_AUTH_MODE=demo
CADENCE_DATABASE_URL=sqlite:///:memory:
CADENCE_EMAIL_BACKEND=disabled
CADENCE_SECRET_KEY=<a private random value of at least 32 characters>
CADENCE_DEMO_USERNAME=<the director's shared demo username>
CADENCE_DEMO_PASSWORD=<the director's shared demo password>
CADENCE_BASE_URL=https://<your-project>.vercel.app
```

Set the sign-in credentials and `CADENCE_SECRET_KEY` as secret environment variables in Vercel, then
redeploy to apply changes. If Vercel assigns a different production domain, set `CADENCE_BASE_URL`
to that HTTPS address so session cookies stay secure.

`CADENCE_AI_ANALYSIS_URL` is optional. When set to an HTTPS URL, the AI Analysis tile opens that separate
app. When it is empty, the tile opens a local sample page that clearly labels its fictional findings.

## Keeping the demo in Neon (the 600-project invented backlog)

Connect Neon to the Vercel project (Vercel, Storage or Integrations, Neon). The integration sets
`DATABASE_URL` and `DATABASE_URL_UNPOOLED`; LP-Workflow reads them when `CADENCE_DATABASE_URL` is not
set. So, in the Vercel project:

1. **Delete `CADENCE_DATABASE_URL`** (the `sqlite:///:memory:` value above wins over Neon's variables).
2. Keep the other variables above. Nothing else is needed: a demo on Postgres uses the invented team in
   `seed/config` and daily imports by itself (`CADENCE_CONFIG_DIR` and `CADENCE_IMPORT_MODE` still win if set).
3. Redeploy and open the site once. The first start creates the tables and loads 600 invented projects
   with 30 business days of history (a few seconds; if a time limit cuts it short, the next start carries
   on). Later starts only check that it is complete.

Sign in with the shared username and password, then pick anyone from the invented team, for example
Dana Whitfield (director) for the Board. The test-scenarios page is hidden in this mode, because those
jobs belong to the in-memory demo. Decisions and notes now persist in Neon and everyone sees the same
data. A database that already holds other imports is never seeded or changed by this step.
Use invented data only: never import a real Light Plan export into the hosted demo.

## What the demo contains

* The home page splits into AI Analysis and LP-Workflow. Use **Workspaces** to return to it from a role.
* Sign in with the shared username and password, then choose Admin, Engineer, Manager, Permitting, or Vendor.
  Use **Switch role** to return to the role picker. Demo access lasts 12 hours by default.
* **Admin One → Imports** has a one-time practice upload. Download a sample export from the page and upload it as-is. An invalid sample leaves the exercise open. A successful sample is validated in a separate database and locks the exercise in that browser. The shared demo queue uses its own synthetic import.
* **Test scenarios** lists 21 fictional jobs across related fiber routes. Each gives the starting role and
  a task to try. The demo seeds one opening snapshot into in-memory SQLite. Its 22 source rows include
  one duplicate for testing, and use the documented Light Plan fields and date format.
* **Download Light Plan CSV** exports the selected jobs with the same engineering-editor fields and date
  format as the Light Plan JSON download, including engineering notes and redline summaries.
  Job downloads follow the filters for that list. Reports and history can be downloaded as Excel workbooks.
* Workflow actions work against that in-memory data and disappear when the Vercel instance restarts.
  The demo never sends updates to Light Plan and has email disabled.

The shared credentials give access to the synthetic demo. Use sample data only.

## Deploy

Import `alsaki99/LP-Workflow` into Vercel with the repository root as the project root, set the environment
variables above, and deploy the `codex/director-demo` branch. Vercel detects the FastAPI app from
`app.py` and installs the pinned runtime dependencies declared in `pyproject.toml`.
