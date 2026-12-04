# Hosted director demo

The Vercel entry point is the root `app.py`. It runs only when configured for the isolated synthetic
demo, so the hosted URL cannot fall back to the passwordless development login or a persistent database.

## Vercel environment variables

Set these for Preview and Production before sharing a deployment:

```text
CADENCE_ENV=production
CADENCE_AUTH_MODE=demo
CADENCE_DATABASE_URL=sqlite:///:memory:
CADENCE_EMAIL_BACKEND=disabled
CADENCE_SECRET_KEY=<a private random value of at least 32 characters>
CADENCE_BASE_URL=https://<your-project>.vercel.app
```

Keep `CADENCE_SECRET_KEY` in Vercel's encrypted environment settings. Do not commit it. If Vercel assigns
a different production domain, set `CADENCE_BASE_URL` to that HTTPS address so session cookies stay secure.

`CADENCE_AI_ANALYSIS_URL` is optional. When set to an HTTPS URL, the AI Analysis tile opens that separate
app. When it is empty, the tile opens a local sample page that clearly labels its fictional findings.

## What the demo contains

* The home page splits into AI Analysis and LP-Workflow.
* LP-Workflow offers four no-password sample roles: engineer, manager, permitting and vendor.
* Startup generates two randomized synthetic exports in temporary storage and imports them into an
  in-memory SQLite database. This gives the stage queues, manager rollups and performance pages sample
  history without a database service or durable records.
* Workflow actions work against that in-memory data and disappear when the Vercel instance restarts.
  The demo never sends updates to Light Plan and has email disabled.

This is a public demo sign-in, not company authentication. Anyone with the Vercel URL can choose a role.
Use synthetic data only; never add real exports, names or job IDs to this deployment.

## Deploy

Import `alsaki99/LP-Workflow` into Vercel with the repository root as the project root, set the environment
variables above, and deploy the `codex/director-demo` preview branch. Vercel detects the FastAPI app from
`app.py` and installs the pinned runtime dependencies from `requirements.txt`.
