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
