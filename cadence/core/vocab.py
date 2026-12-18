"""Fixed vocabularies from the Light Plan export (handover 6.4, 7.1, 9)."""

ENG_STATUSES = (
    "Engineering in Progress",
    "Engineering Received",
    "Engineering Redline",
    "Engineering Approved",
    "Engineering On Hold",
    "Cancelled",
    "Pending Executed SOW",
)
PERMIT_STATUSES = (
    "Not Started",
    "Permit Submitted",
    "Permit Rejected",
    "Permit Approved",
    "Permit Issued",
    "On Hold",
    "Closed",
    "Canceled",
)
COURTS = (
    "engineer",
    "vendor",
    "permitting",
    "authority",
    "on_hold",
    "done",
    "excluded",
    "needs_look",
)
COURT_LABELS = {
    "engineer": "Engineer",
    "vendor": "Vendor",
    "permitting": "Permitting",
    "authority": "Authority",
    "on_hold": "On hold",
    "done": "Done",
    "excluded": "Excluded",
    "needs_look": "Needs a look",
    "any": "All active work",
}
WAITING_COURTS = ("vendor", "permitting", "authority")
QUEUE_HIDDEN_COURTS = ("excluded", "done")
ROLES = ("engineer", "manager", "permitting", "vendor", "admin")

MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
BAD_DATE = "BAD_DATE"
FUTURE_DATE = "FUTURE_DATE"
BAD_JOB_ID = "BAD_JOB_ID"
UNKNOWN_STATUS = "UNKNOWN_STATUS"
UNKNOWN_PERMITSTATUS = "UNKNOWN_PERMITSTATUS"
DUPLICATE_ACTIVE_JOB_ID = "DUPLICATE_ACTIVE_JOB_ID"
NO_RULE_MATCHED = "NO_RULE_MATCHED"
NO_ENGINEER_FOR_MARKET = "NO_ENGINEER_FOR_MARKET"
UNKNOWN_OSP_ENGINEER = "UNKNOWN_OSP_ENGINEER"
MISSING_AGE_DATE = "MISSING_AGE_DATE"
DUPLICATE_OBJECTID = "DUPLICATE_OBJECTID"
DECISION_NOT_IN_EXPORT = "DECISION_NOT_IN_EXPORT"
EXCEPTION_CODES = (
    MISSING_REQUIRED_FIELD,
    BAD_DATE,
    FUTURE_DATE,
    BAD_JOB_ID,
    UNKNOWN_STATUS,
    UNKNOWN_PERMITSTATUS,
    DUPLICATE_ACTIVE_JOB_ID,
    NO_RULE_MATCHED,
    NO_ENGINEER_FOR_MARKET,
    UNKNOWN_OSP_ENGINEER,
    MISSING_AGE_DATE,
    DUPLICATE_OBJECTID,
    DECISION_NOT_IN_EXPORT,
)
EXCEPTION_HELP = {
    MISSING_REQUIRED_FIELD: (
        "Row is missing objectid, permitname, status, permitstatus or market. Not imported."
    ),
    BAD_DATE: "A date could not be read. The field was left empty.",
    FUTURE_DATE: "A date is after today.",
    BAD_JOB_ID: (
        "The job ID does not follow MARKET.PROJECT.SEGMENT.SECTION.LETTER, "
        "or disagrees with the row's own fields."
    ),
    UNKNOWN_STATUS: "Engineering status is not in the known list.",
    UNKNOWN_PERMITSTATUS: "Permit status is not in the known list.",
    DUPLICATE_ACTIVE_JOB_ID: "More than one live row shares this job ID.",
    NO_RULE_MATCHED: "No rule covers this status combination.",
    NO_ENGINEER_FOR_MARKET: "The market has no engineer in markets.yaml.",
    UNKNOWN_OSP_ENGINEER: (
        "The OSP Engineer in Light Plan is not a known engineer in LP Flow. "
        "The engineer for the market was used instead."
    ),
    MISSING_AGE_DATE: "The date used for age is blank, so time in state was used instead.",
    DUPLICATE_OBJECTID: "The same object ID appears more than once in the file. The most recently edited row was kept.",
    DECISION_NOT_IN_EXPORT: (
        "A decision made in LP Flow is not what the latest Light Plan export shows. "
        "Check Light Plan and decide again if needed."
    ),
}

# Fields tracked by the diff engine (handover Chunk 11).
TRACKED_FIELDS = (
    "engineering_received",
    "internal_redline",
    "engineering_approved",
    "engineering_in_progress",
    "engineering_on_hold",
    "engineering_cancelled",
    "estimated_issued",
    "permit_number",
    "market",
    "vendor",
)
