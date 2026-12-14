# Hosting a test copy of LP-Workflow (synthetic data only)

For trying LP-Workflow with the invented dataset in `seed/` before IT approves real hosting. **Never load a real
Light Plan export into any of these services**: they are outside the company (AGENTS.md rule 2; check with your
manager and IT before using any of them, even with invented data). Free tiers change; check each provider's
current terms before you rely on them.

## What the app needs

* A **Postgres database** (LP-Workflow runs on Postgres 16; SQLite only works where the disk is permanent).
* One **web process** running `uvicorn cadence.web.app:create_app --factory` with these settings:
  `CADENCE_DATABASE_URL`, `CADENCE_SECRET_KEY` (a long random string), `CADENCE_ENV=dev` (the only mode that
  starts until real sign-in exists), `CADENCE_CONFIG_DIR=seed/config` for the invented team, and
  `CADENCE_IMPORT_MODE=recurring` (the invented dataset is 30 daily exports; the default `initial` mode accepts
  only the first import and records decisions as LP-Workflow's own).
* **A password in front of it.** The dev login lets anyone who reaches the page sign in as anyone, including
  an admin. Only use a host that can put the whole site behind a password or a team login, or keep the link
  private and short-lived.

## Free database options (Postgres)

| Service | Notes |
|---|---|
| **Neon** | Serverless Postgres with a free plan; sleeps when idle and wakes on the first query. Good fit: the app opens a few connections and the data is small. |
| **Supabase** | Free Postgres project; pauses after a period of no use on the free plan. Use only its database, not its other features. |
| Self-run Postgres in Docker | `docker run postgres:16` on any machine you control; free, but only reachable where that machine is. |

Load the invented dataset into any of them from your own computer:

```bash
export CADENCE_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require'
pip install -r requirements-postgres.txt
bash scripts/seed_demo.sh
```

`seed_demo.sh` creates the tables (`cadence db upgrade`) and imports 30 days of history for 600 invented projects
and 8 engineers. The database URL holds a
password: keep it in `.env` or the host's secret settings, never in Git.

## Free app hosting options

| Service | Notes |
|---|---|
| **Render** | Runs the repository's `Dockerfile` as a web service; the free plan sleeps when idle. Set the start command to the uvicorn line above and the settings as environment variables. |
| **Your own laptop** | `make seed-demo` then `CADENCE_DATABASE_URL=sqlite:///data/seed.db CADENCE_CONFIG_DIR=seed/config CADENCE_IMPORT_MODE=recurring make run`, and sign in as the director (Dana Whitfield). Free, private, and the safest way to show the director. |
| Vercel | Not a good fit: it runs short-lived functions with no permanent disk, so it needs the hosted Postgres above plus a small entry file and a separate step to create the tables and load data. |

**Recommended for a demo to the director:** your laptop with `make seed-demo` (nothing leaves the machine). For a
link others can open: Neon for the database and Render for the app, behind a password, with the invented data
only, and removed after the review.
