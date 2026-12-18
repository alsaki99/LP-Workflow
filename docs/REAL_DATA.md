# Running LP Flow on real Light Plan data

*Authorized 2026-12-18.* Real Light Plan data may live in **two places only**: the hosted database (Neon through
Vercel) and local private databases. It never goes into git, issues, pull requests, logs, screenshots that are
committed, or any AI prompt. Code, tests and fixtures stay synthetic. LP Flow still never writes to Light Plan:
data comes in as exported files.

## What `CADENCE_DATA_MODE=real` does

* Never loads anything on its own: no 600-project backlog, no in-memory scenarios. It only migrates the schema.
* Hides the Demo workspace pieces: practice import, built-in sample PDFs, `/demo-scenarios`.
* Refuses the synthetic generators against the configured database (`cadence seed records`).
* Shows a small "Live data" marker in the header and sidebar.
* Keeps the shared demo password gate (`CADENCE_DEMO_USERNAME`, `CADENCE_DEMO_PASSWORD`) in front of the site.
* Refuses to start with an in-memory SQLite database.
* Uses `config/` for rules and the placeholder setup admin, and `CADENCE_IMPORT_MODE=initial` unless you set it
  (set `recurring` only if the team will keep importing daily Light Plan exports).

## Go-live steps

1. **Vercel settings** (Production): `CADENCE_DATA_MODE=real`, a **new** `CADENCE_DEMO_PASSWORD` (the old one
   was shared with demo viewers; also change `CADENCE_DEMO_USERNAME` if it was shared), `CADENCE_DATA_DIR=/tmp/lpflow`
   (Vercel's disk is read-only except `/tmp`), and remove any `CADENCE_CONFIG_DIR=seed/config` and
   `CADENCE_IMPORT_MODE=recurring` left over from the demo. Redeploy.
2. Open the site, pass the password gate, and sign in as the setup admin (`Admin One`, from `config/users.yaml`).
3. **Admin, Data, Back up and clear.** Type `CLEAR`. The invented demo data is copied into a backup schema in
   the same database, then every table is emptied. Migrations stay. You can sign in again as the setup admin.
4. **Admin, People, Upload a people file.** Columns: `email,name,title,roles,markets,vendor`. Include at least
   one admin (the setup admin stops working the moment the database has people). Review the preview, then
   save. Market codes in the file create the markets; `MKTA1:primary;MKTB1:backup` sets the primary. Sign out
   and sign in as yourself.
5. **Admin, Imports.** Upload the Light Plan engineering export. Uploads of more than a few MB may exceed
   Vercel's request size limit (about 4.5 MB); if so, run the import from a trusted machine against the same
   database (`CADENCE_DATABASE_URL=... cadence import <file>`) instead.
6. Check the board, the Markets page and a few jobs against Light Plan.

## Getting the synthetic data back

Admin, Data lists every backup. **Restore this backup** (type `RESTORE`) clears what is there and copies the
backup back. The current data is saved as its own "before a restore" backup first, so a restore can be undone.
A backup from before a database upgrade cannot be restored after it. From a shell: `cadence data backups`,
`cadence data backup-and-clear --confirm CLEAR`. In Postgres the copy is the schema `backup_<date>_<time>`; to
delete one for good, `DROP SCHEMA backup_... CASCADE` and delete its row in `data_backups`.

## Remaining risks

* **One shared password**, then "pick any person". Anyone with the password can act as anyone, including an admin.
  There is no per-person sign-in until SSO exists. Treat the password like the data.
* **The repository is public.** It holds no real data, but it shows how the system works and its config
  placeholders. Make it private (and rotate anything that was ever in it).
* **Backups hold real data** in the same database; deleting data means deleting the backup schemas too.
* Attached job files (prints and markups) are stored on disk, not in the database. On Vercel the disk is
  temporary, and Back up and clear does not touch files. Real files need persistent storage first.
* A cleared database in another serverless instance may serve a cached page for a moment.
* Logs carry counts and masked identities only, but Vercel keeps them; do not add logging of records.
