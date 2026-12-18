# Seed data: a realistic invented backlog

Everything here is **invented**: people, markets, towns, vendors, job IDs and notes. Nothing comes from
Light Plan or any real project. Use it for demos and screenshots, never as a stand-in for real exports.

## What it is

`cadence/seed.py` simulates each project's life, step by step, instead of picking random dates per
status (which is what `cadence fixtures make` does, and why it shows 400-day waits).

* Vendor design takes 15-45 days (about one in seven overruns, so a few are late).
* Engineering review takes 0-3 business days; about one in five takes 3-8.
* About 30% of first reviews and 15% of later ones are redlined; the vendor returns them in 1-5 business days.
* Approved jobs are submitted for permit in 2-10 days; the authority decides in 15-60 days.
* About 15% of permits are rejected: back to engineering, redline, vendor revises, review, approve, resubmit.
* Approved permits are issued in 3-15 days; as-builts arrive 20-90 days later (the simulation keeps the date, but Light Plan no longer exports it, so the files do not carry it); about half then close.
* About 40% of permit numbers stay blank after approval and issuance. The others keep the same number
  through closeout.
* Engineering notes include dated review entries and vendor replies. Redline summaries describe the
  markup and the revision requested on separate lines.
* Side states: cancelled, engineering on hold, permit on hold, Pending Executed SOW, re-engineered.
* Dates are consistent and weekday-only, and nothing is dated after the "as of" day (except the
  `estimated_issued` forecast).

The generator writes **one export per business day** (30 by default), each the state of every project that
morning, so the app has real day-to-day changes for its trends and performance pages.

People and markets are in `seed/config/`: 8 engineers (one primary per market, the next one as backup), a
director (Dana Whitfield, manager and admin), a second manager, 3 permitting members and an admin, over 8
markets (`MKNTH` ... `MKHLL`). `rules.yaml`, `reasons.yaml`, `kpis.yaml` and `lesson_tags.yaml` are
byte-identical copies of `config/` (a test enforces this); change the rules in `config/` and copy them over.

The 600 distinct jobs yield 624 source rows on the final day. Eighteen job IDs have a cancelled
predecessor and six have two active rows. Those active duplicates appear under separate object IDs in
Exceptions. The seed also includes one Received job with no `engineering_received` date, one job whose
`related_section` disagrees with its job ID, and two Pending Executed SOW rows.

The files use the 45-column Light Plan layout (`config/lightplan.yaml`). The invented `OSP Engineer` column is
the market's primary engineer for most jobs, the backup for about one in twelve, blank for about one in
twenty-five, and one job names a person LP Flow does not know (raising `UNKNOWN_OSP_ENGINEER`).

## Regenerate and load

```bash
make seed-demo        # resets data/seed.db, generates 600 projects x 30 days, imports them oldest first
CADENCE_DATABASE_URL=sqlite:///data/seed.db CADENCE_CONFIG_DIR=seed/config CADENCE_IMPORT_MODE=recurring make run
```

Dates are relative to today (New York time), so the data never looks stale. Sign in as
`dana.whitfield@example.com` (director) or any engineer in `seed/config/users.yaml`.

Options (environment variables for the script): `SEED_PROJECTS` (default 600) and `SEED_DAYS` (default 30).
To generate files only:

```bash
cadence seed make --as-of 2026-12-14 --out data/seed --projects 600 --days 30 --seed 7
```

That writes `engineering_editor-MM-DD-YYYY_06_00_00.json` per business day and `projects.csv` (a readable
summary of source rows including duplicates as of the last day). The command's own default is 120 projects; with only 120 an engineer's
review queue is often empty, so the script uses 600. `seed/projects.csv` is a reviewable snapshot of
`--as-of 2026-12-14 --seed 7 --projects 600`; a test checks that the generator still reproduces it. The
daily JSON files and databases are never committed.

The script also adds a few LP-Workflow records through the normal store functions (`cadence seed records`:
vendor forecasts on vendor-held jobs and notes on late engineer jobs).

## Loading a hosted Postgres

Set `CADENCE_DATABASE_URL` before running the script, for example
`CADENCE_DATABASE_URL=postgresql+psycopg://user:password@host/dbname bash scripts/seed_demo.sh`.
The script then loads into that database and **deletes nothing**, so point it at an empty database
(the Postgres driver is in `requirements-postgres.txt`). Run the app against it with the same
`CADENCE_DATABASE_URL`, `CADENCE_CONFIG_DIR=seed/config` and `CADENCE_IMPORT_MODE=recurring`.
