# Open questions

Nothing here blocks the build; each one changes config or one adapter, not the design. Items marked
**(handover §12)** are the decisions the handover already left open.

The December user-stories review workbook (`docs/Cadence_user_stories_review.xlsx`) records 27 decisions (D1 to
D27). Answers agreed in that review are summarized below; this file and `config/` are the current sources for
remaining questions and rules.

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
* **A permit on hold stops vendor work too** (answered 4 Dec 2026): R07 and R08 exclude a held permit, so R12
  puts the whole job on hold.
* **D7:** no coordinator role. **D12:** every manager sees every region. **D16:** unassigned jobs go on the
  manager's to-do.

## Still open

* **Priority One lifecycle (task 02, pilot default).** The flag stays through handoffs and reassignment, ends when
  the job completes or is cancelled, and a reopened cycle starts unflagged. Confirm that, whether it should expire
  after some number of days, who besides managers and admins may set it, and whether a late Priority One job should
  also notify someone.


* **KPI targets:** are 2 business days to decide and 2 to return a redline the right targets for the Team
  performance page (`config/kpis.yaml`)? Should any KPI be shown against a goal, not only as a number?
* **Daily export audit (M7):** a bot will be planned; it should drop the export into `data/incoming/` and run
  `cadence import-latest`, `cadence reconcile` and `cadence decisions verify`.

* **Real sign-in.** Which identity provider (IT)? Until it exists the decision log cannot prove who decided.
* **Light Plan bot:** IT approval, mechanism and service account (`docs/LP_BOT.md`).
* **Mail:** sender mailbox, which events email people, and how often (deferred by the team).
* **Should send-back reasons go into Light Plan's internal-redline notes** when the bot applies them?

## Decisions for the team (handover §12)

1. ~~Who owns "Permit Rejected while Engineering Approved" (rule R05)?~~ Answered in the December manager
   review: the job returns to engineering, and the engineer sends it back with a redline. See M4 above.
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
6. ~~Calendar days or business days for ages?~~ Answered: each rule sets its own age unit; business-day ages
   skip weekends only. The team chose not to maintain a holiday calendar (`rules.yaml` `holidays` stays empty).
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
14. ~~Where does the 48-hour redline return target live?~~ Answered: the vendor redline clock is fixed at two
    business days in `config/rules.yaml` R07.
15. Is "Engineering in Progress" really one status for due diligence, PO and polygons? Do engineers
    need those split out?
16. What does a cancelled row followed by a new row with the same job ID mean: a replacement?
    (LP-Workflow keeps the live row and shows the cancelled one as "superseded".)

## Things this build does not do (by design, from the handover)

* No direct write-back to Light Plan, no LP login/API/browser automation, no mailbox intake, and no AI-based
  analysis. Approve, send-back and reopen actions are recorded in LP-Workflow's local decision log; a person
  can download an update file, but no bot applies it to Light Plan.
* No SharePoint links or folder creation, and no manager digest.
* No SSO. No Microsoft Graph email. The development login is not suitable for shared use.

## Checks that still need a real environment or data

* **Company hosting.** GitHub Actions built and smoke-tested the Docker image on 4 Dec 2026
  ([run 47368322150](https://github.com/alsaki99/LP-Workflow/actions/runs/47368322150)); the approved host,
  persistent storage, secrets and scheduled jobs have not been validated.
* **Real data.** Everything was built and tested on synthetic data. The four review gates in
  `docs/PROGRESS.md` still need a person with the real export.
* **Daily-report buckets.** `cadence reconcile` approximates the daily report's buckets from export fields. The
  logic behind the real report is not known, so expect differences on the first real run.

* **Specialist coverage (pilot).** The pilot models the specialist as the sole engineer of one market. Does the team
  want a specialist role or skill tag that routes jobs across markets? Until decided the pilot uses market ownership.

* **Review timing and backdating (task 05).** ANSWERED 2026-12-17 by the user for the timing part: two business
  days, rounded up to the end of the second business day (Monday 12 PM is due Wednesday 5 PM; the time of day of
  the receipt does not matter, and a job is late from 5 PM, `business_day_ends` in `config/rules.yaml`). Still
  open: how far back may an engineer
  backdate before a manager must enter it? The pilot only flags receipts older than `intake.flag_receipt_older_than_days`
  (5) and ones dated before the current review period.
* **Same revision, different day.** A repeat of the revision under review never restarts the clock, whatever the day.
  Should a re-send after, say, a week of silence count as a new delivery?
* **Who records permit events (task 05).** Answered for the pilot (2026-12-17): any engineer who can see the job, and the
  job's own vendor, may record permit events, as well as managers and permitting; the history names who recorded it
  and that it was an outside event. Permitting gets its own entry point later. Still open: should vendors keep this
  once permitting is let in? (`intake.permit_events_recorded_by`)
* **Unmatched deliveries.** Cases wait on the To-do page with no resolution step until task 10. Who owns matching them, and
  should an ID that matches several live rows ever be matched automatically?
* **Are markups mandatory? (task 06)** Attaching files is optional today. Should a send-back require at least one markup, and should a delivery require its print? Which file types beyond PDF, PNG and JPG (for example DWG or Bluebeam files) are needed, and what is the real size limit?
* **Where do real files live? (task 06)** The pilot stores bytes in a private folder. Which approved internal storage or SharePoint library should IT use, and how long must files be retained?

## Construction and field changes (task 07)

* ~~**Do GDBs run in parallel with construction?**~~ ANSWERED 2026-12-18 by the user: yes. "We usually ask vendors to get us GDBs within 7 days of permit approval so cx can use it too." The GDB clock (`gdb:` in rules.yaml) starts at permit approval and runs beside permitting and construction; see DECISIONS.md. Earlier wording: the pilot treated GDB and as-built receipt as evidence for closeout, not as a separate stage the vendor holds. If GDBs are requested at issuance and arrive during construction, the as-built receipt may legitimately precede the last field change; confirm whether that receipt should count.
* **What evidence permits closeout?** The pilot requires the explicit closeout action plus an as-built receipt entered after the current cycle began (`construction.closeout_evidence: receipt_in_cycle`). Alternatives: any receipt, a manager sign-off, or the Light Plan export showing as-builts. Set `explicit` in `rules.yaml` to require only the action.
* **Which field-change categories need a new permit?** Supplement is routed to refiling, addendum to resume, redesign and other make the engineer choose. Confirm the categories, their labels and whether a supplement may ever resume directly.
* **Where does a rejected supplement go?** Back to engineering review (default) or straight back to construction (`supplement_rejected_goes_to`).
* **Who may record construction once non-engineers have access?** Pilot: the assigned engineer and managers. Confirm whether permitting should record supplement filings themselves.
* **Should open construction ever count as late?** The defaults give in-construction work a 180 day clock, review two business days, supplement filing seven days and the authority 45 days. These are placeholders.


* **Where should a new review note go in Light Plan?** Until the team decides how it maps to `engineering_notes` or `redline_summary`, notes recorded in LP Flow appear only in the Activity sheet and the job history, never in the Light Plan file.
* **Which Light Plan fields count as manual entry?** Changes lists status, permit status, vendor and the five date fields LP Flow can move. Confirm the list, and whether a vendor change is entered in Light Plan or by the vendor.
* **Who receives a flagged issue? (task 12)** The engineer picks any manager or admin. Should it go to a named manager per market (or a shared queue) instead, and should an unanswered flag escalate after some days?
* **Should an in-house refile be allowed at all? (demo rehearsal)** `intake.allow_inhouse_refile` lets an engineer record that a rejected permit was fixed in house (correction note required) without a send-back, new revision and re-approval. Should a manager have to agree first, should it be limited to certain rejection reasons (for example a pole or route change always needs a new revision), and should it close the permit follow-up automatically? **Answered 2026-12-18 (partly):** yes, closing the follow-up is automatic. The refile (and a re-approval after a send-back) writes a "resolve" event for the permit follow-up with the engineer as actor; history keeps both. Manager agreement and per-reason limits are still open.
* **GDB clock: calendar or business days?** The user said "7 days", so `gdb.unit` defaults to `calendar_days` (approved Monday 14 Dec, due Monday 21 Dec at 5 PM Eastern). Set `unit: business_days` for Wednesday 23 Dec. Also confirm: who is told when GDBs are late (the manager To-do lists them now, no email), whether a GDB receipt before the permit is issued should also count toward closeout, and whether older approvals should start no clock (`gdb.start_from`).
* **Confirm the exact export key for OSP Engineer.** `config/lightplan.yaml` uses `osp_engineer` for the "OSP Engineer" column and the importer also accepts the label, so both work today. If Light Plan's JSON export names it differently, change the `key` there (and `engineer_column` if it is not the engineer column). Also confirm that CSV exports from LP Flow should have the keys as their first row (as before) or the Light Plan labels (`csv_header: label`), how the engineer is written in Light Plan (name, "Last, First" or email), and whether the Design Change Proposed column is a date (the layout says date; LP Flow keeps it as text).
* **Should the OSP Engineer outrank the market for everything?** It now decides the owner of the job's review, construction record and watcher lists. Should a job whose OSP Engineer is not in the market's team still be visible to that market's other engineers (today only the named engineer, managers and the market's permitting members see it)?

* **Who should be able to clear the live database, and should it ever be allowed once real data is loaded? (real data)** Today any admin can use Admin, Data after typing CLEAR; every clear is first copied into a backup schema, and restoring is possible. Should it be disabled (or need a second admin) after go-live, and how long should backups be kept (they hold real data in the same database)?
* **Real-data hosting risks to accept or fix (real data)**: a shared password gate with "pick any person" sign-in (no per-person identity), no SSO, a public repository, uploaded job files on Vercel's temporary disk, and Vercel's request size limit for the Light Plan export. See `docs/REAL_DATA.md`.
