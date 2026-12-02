# Open questions

Nothing here blocks the build; each one changes config or one adapter, not the design. Items marked
**(handover §12)** are the decisions the handover already left open.

The user-stories workbook (`docs/Cadence_user_stories_review.xlsx`) holds a wider list of 27 decisions (D1 to D27)
for the team review, covering scope, ownership, vendors, sign-in and rollout. Several restate the questions below
(for example its D15 and D16 and questions 2 and 5 here). After the review, record each answer in this file or in
`config/` so there is one list.

## Decisions for the team (handover §12)

1. **Who owns "Permit Rejected while Engineering Approved" (rule R05)?** Currently the engineer
   ("Respond to permit rejection"). In the demo data 17 of 400 items sit here. If permitting owns the
   response, change `court` on R05 in `config/rules.yaml`; no code changes.
2. **Real market codes and the market-to-engineer map** (`config/markets.yaml`, placeholders today).
   Also: how do the three "ZZZ" catch-all codes map to the 7 or 8 real markets? Who covers when an
   engineer is out? (Today every engineer listed for a market is assigned; first is primary.)
3. **Is the export the full table or only recently edited rows?** Last-edit dates in the one real file
   ran 29 Oct to 24 Nov, which looks like a recent-edit slice. If it is partial, `REMOVED` events will
   be noisy and items will vanish. Set `emit_removed_events: false` in `rules.yaml`.
4. **Digest send time and email path.** 7 AM, or after the daily data pull? The daily report goes out
   mid-morning, which suggests a manual export; a 7 AM digest would show yesterday's data. SMTP relay or
   Microsoft Graph? (The code ships a file backend and an SMTP backend; Graph is not built.)
5. **Hosting and single sign-on.** `CADENCE_ENV=production` refuses to start until an SSO `AuthProvider`
   exists (see `docs/RUNBOOK.md`, "Before real users").
6. **Calendar days or business days for ages?** `age_unit` in `rules.yaml` (holidays list included).
7. **The lesson reason tags** in `config/lesson_tags.yaml` are placeholders.

## From the swimlanes (for the workflow coordinator)

8. Is `as_builts_received` the field that records GDB receipt? Rule R13A assumes yes.
9. Are GDBs requested when the permit is **Approved** or when it is **Issued**? The diagram goes
   Approved to Request GDBs; R13A keys off Issued.
10. What does `Pending Executed SOW` mean in practice (waiting on the PO or Finance?). It currently lands
    in "Needs a look" because no rule covers it.
11. The "Rejected?" decision in the diagram feeds the same "Plans rejected?" box as an engineering
    rejection. Does a permit rejection use the same fields (internal redline date, IR notes)?
12. Who writes the response letter today, and where is it stored? (The diagram says "we should".)
13. "Vendor invoices us" sits in the GIS lane. Who provides GDBs, and who handles the invoice?
14. Where does the 48-hour redline return target live? The diagram records an internal redline date and
    an estimated approval date, but no vendor return due date.
15. Is "Engineering in Progress" really one status for due diligence, PO and polygons? Do engineers
    need those split out?
16. What does a cancelled row followed by a new row with the same job ID mean: a replacement?
    (Cadence keeps the live row and shows the cancelled one as "superseded".)

## Things this build does not do (by design, from the handover)

* No write-back to Light Plan, no approve/reject buttons, no redline due dates, no mailbox intake, no AI.
* No SharePoint links or folder creation, no manager digest.
* No SSO. No Microsoft Graph email.

## Things I could not verify in this build environment

* **The Docker image was not built.** Docker is not available where this was built. The `Dockerfile`,
  `docker-compose.yml` and `scripts/ci_docker.sh` are written and the compose file parses, and the app
  was run from an `/app`-style copy of the source, but run `scripts/ci_docker.sh` on a machine with
  Docker before relying on the image.
* **Real data.** Everything was built and tested on synthetic data. The four review gates in
  `docs/PROGRESS.md` still need a person with the real export.
* **Daily-report buckets.** `cadence reconcile` approximates the daily report's buckets from export fields. The
  logic behind the real report is not known, so expect differences on the first real run.
