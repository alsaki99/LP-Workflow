# Open questions

Nothing here blocks the build; each one changes config or one adapter, not the design. Items marked
**(handover §12)** are the decisions the handover already left open.

The user-stories workbook (`docs/Cadence_user_stories_review.xlsx`) holds a wider list of 27 decisions (D1 to D27)
for the team review, covering scope, ownership, vendors, sign-in and rollout. Several restate the questions below
(for example its D15 and D16 and questions 2 and 5 here). After the review, record each answer in this file or in
`config/` so there is one list.

## Answered in the December 2026 review

The plan that follows from these is `docs/PLAN.md`.

* **D2 (read-only or own log):** LP-Workflow keeps its own decision log.
* **D19 (official record):** an approval made in LP-Workflow by engineering is the official record. The log must be
  immutable.
* **E10 (Light Plan updates):** a bot will later update Light Plan from LP-Workflow's decisions. Not built now;
  its brief is `docs/LP_BOT.md`. AGENTS.md rule 1 still applies until then.
* **E2 (stale):** an engineer item is late if not resolved within 2 business days. Engineer items only; vendors
  will set their own forecast when they pick up work.
* **D18 (redline clock):** 2 business days, fixed. After that the redline is marked late.
* **E4 (reasons):** both: built-in common reasons with custom text, for why an item is on a list and for
  approve and send-back decisions.
* **D15, E13 (coverage):** every engineer on a market sees all of its items; managers can assign a market to
  more than one engineer.
* **Who decides:** engineers and managers can both approve or send back.
* **D17, E14 (re-engineering):** only LP-Workflow tracks it. In Light Plan the engineering approved date is
  cleared and Engineering in Progress is populated.
* **D22, E8, E11 (mail):** deferred; mailbox and notifications will be worked out later.
* **Job ID parts (E5):** stored separately for filtering, named Market, Project, Segment, Section and
  Permit letter.

* **Holidays:** business days skip Saturday and Sunday only.
* **Vendor forecast:** entered in LP-Workflow (built on the job page).
* **Wording:** the screen says "Late", not "Stale".
* **Name:** the product is called LP-Workflow.

## Answered: Manager tab (December 2026)

* **M4:** a permit rejection goes back to engineering; the engineer sends it to the vendor with a redline.
* **Markets:** linked in the app; `markets.yaml` only seeds the first list.
* **Permitting members:** several per market are allowed.
* **Vendor reassignment:** goes to Light Plan through the update file and waits for an export to confirm it.
* **Daily audit (M7):** not now; a bot will be planned.
* **Rejection rate:** show both the permit rejection rate on an engineer's approvals and their send-back rate.
* **Manager e-mail:** not now.
* **D4 (Tableau):** build our own trends; do not copy the daily report.
* **D7:** no coordinator role. **D12:** every manager sees every region. **D16:** unassigned jobs go on the
  manager's to-do.

## Still open

* **Should a permit on hold stop vendor work too?** Today a received submission on a held permit is on hold
  (R04 excludes it), but design and redline work carry on (R07 and R08 come before R12). If a held permit should
  hold everything, add `permit_status_not: ["On Hold"]` to R07 and R08 in `rules.yaml`.

* **KPI targets:** are 2 business days to decide and 2 to return a redline the right targets for the Team
  performance page (`config/kpis.yaml`)? Should any KPI be shown against a goal, not only as a number?
* **Daily export audit (M7):** a bot will be planned; it should drop the export into `data/incoming/` and run
  `cadence import-latest`, `cadence reconcile` and `cadence decisions verify`.

* **Real sign-in.** Which identity provider (IT)? Until it exists the decision log cannot prove who decided.
* **Light Plan bot:** IT approval, mechanism and service account (`docs/LP_BOT.md`).
* **Mail:** sender mailbox, which events email people, and how often (deferred by the team).
* **Should send-back reasons go into Light Plan's internal-redline notes** when the bot applies them?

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
    (LP-Workflow keeps the live row and shows the cancelled one as "superseded".)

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
