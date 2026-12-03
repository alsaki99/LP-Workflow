# Swimlane mapping

Source: `Engineering Process Swimlanes.vsdx` (the process owner's updated copy, 24 Nov 2026). Lanes in the
diagram: Permitting, Engineering, Vendor, GIS Team, Finance. Every box below is quoted or closely
paraphrased from the diagram. "Visible?" means LP-Workflow can see it in the Light Plan export.

LP-Workflow only reads the engineering layer export, so it sees the **Light Plan field changes**, not the
emails, SharePoint uploads, GIS work or Finance steps around them. The rules in `config/rules.yaml`
turn those field changes into "whose move is it".

## Flow, step by step

| # | Diagram step | Lane | Light Plan signal | Visible? | LP-Workflow rule / court |
|---|---|---|---|---|---|
| 1 | Data management. Added to sections layer only. Forecasting etc. | GIS / data | none | No | n/a |
| 2 | KMZ shared with vendor for assigned sections | Engineering | none | No | n/a |
| 3 | MS1. Due diligence. **"Engineering in Progress populated"** | Vendor | `status = Engineering in Progress`, `engineering_in_progress` date | Yes | **R08** vendor: "Vendor designing" |
| 4 | POR reviewed / processed | Finance | none | No | n/a |
| 5 | Create PO, PO shared with vendor via email | Finance | none | No | n/a |
| 6 | Vendor does due diligence, submits polygons | Vendor | none | No | still R08 |
| 7 | QC. Submit to intake tool | GIS | none | No | still R08 |
| 8 | GIS populates polygons; "Issue?" loop with "Vendor reviews and resubmits" | GIS / Vendor | none | No | still R08 |
| 9 | Permit polygons created in engineering layer; data management in engineering layer | GIS | none | No | still R08 |
| 10 | Vendor submits plans for review. Emails us the plans | Vendor | none (email only) | No | the gap: see below |
| 11 | Documents uploaded to SharePoint | Engineering | none | No | n/a |
| 12 | QC. Data populated in Lightplan. **"Engineering received populated"** | Engineering | `status = Engineering Received`, `engineering_received` date | Yes | **R04** engineer: "Review submission" |
| 13a | Plans rejected? **Internal redline date populated, IR notes populated, Est. engineer approved date populated**, plans put in redlines folder | Engineering | `status = Engineering Redline`, `internal_redline` date | Yes (not the IR notes or est. approved date) | **R07** vendor: "Vendor revising redline" |
| 13b | Vendor revisions, then back to step 10 | Vendor | `status` stays Redline until Engineering Received is set again | Yes | **R07** until the vendor resubmits |
| 14 | Plans approved? **Engineering approved populated.** Plans moved to approved folder in SharePoint | Engineering | `status = Engineering Approved`, `engineering_approved` date | Yes | **R09** permitting: "Submit permit" (when permit status is Not Started) |
| 15 | Goes to permitting for submission | Permitting | `permitstatus` becomes Permit Submitted | Yes | **R10** authority: "Awaiting authority decision" |
| 16 | "Rejected?" decision | Permitting | `permitstatus = Permit Rejected` | Yes | **R05** engineer ("Permit rejected: send back with a redline"; the route shows Engineering review); **R06** vendor once engineering moves back to Redline, 2 business days |
| 17 | "Approved" decision | Permitting | `permitstatus = Permit Approved`, then Permit Issued | Yes | **R11** permitting: "Permit approved, awaiting issue"; **R13/R13A** after issue |
| 18 | Request GDBs | Engineering | none directly | Partly | **R13A** (provisional, see below) |
| 19 | Provides GDBs. Vendor invoices us | GIS / Vendor | possibly `as_builts_received` | Unknown | **R13A** vendor: "GDBs and as-builts outstanding" |
| 20 | Complete | | `as_builts_received` filled | Unknown | **R13** done |

## What the swimlanes changed in the rules

The handover's draft rules R01 to R14 already matched steps 3, 12 to 17. The swimlanes added:

1. **R13A "GDBs and as-builts outstanding".** The handover treated Permit Issued as the end (R13: done).
   The diagram continues: engineering requests GDBs, the vendor provides them and invoices, then Complete.
   R13A keeps an issued permit in the vendor's court until `as_builts_received` is filled, and goes stale
   after 60 days to match the "GDB outstanding 60+ days" bucket in the daily report. It uses a
   rule-file extension (`when.blank`) that the handover did not define. **Assumption:** `as_builts_received`
   marks GDB receipt. Delete R13A from `rules.yaml` if that is wrong; R13 then handles every issued permit.
2. **R08 covers more than "vendor designing".** "Engineering in Progress" is set at step 3 (KMZ shared,
   due diligence starts), so it spans due diligence, the PO, polygons and the first plan submission.
   LP-Workflow cannot tell those apart. The action label stays "Vendor designing" (from the handover); rename
   it to something like "Vendor pre-design and design" in `rules.yaml` if that reads better.
3. **The "Engineering received" step is the only entry point into the engineer's queue** (R04), and it is
   set by hand after QC (step 12). If nobody populates it, the item never reaches the engineer. See below.

## Things in the diagram LP-Workflow cannot see

* **Step 10 is an email.** The vendor emails the plans and engineering then does QC and sets Engineering
  received. Between the email and the field update, work exists that no export shows. Closing that gap
  needs the mailbox intake that the handover puts out of scope (the events table has `source` for it).
* **SharePoint folders** (approved, redlines) are not in the export.
* **IR notes and "Est. engineer approved date"** are written at step 13a, but the export has no
  est.-engineer-approved field. `estimated_issued` is a different date.
* **"We should populate a response letter"** (a floating note near the permit rejection loop) is a
  proposal, not a current step. There is no field for it.
* **GIS, Finance (POR, PO) and the polygon loop** are outside the engineering layer.

## Questions the diagram raises

See `docs/QUESTIONS.md` (section "From the swimlanes") for the list to take to the workflow coordinator.
