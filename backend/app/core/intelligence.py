"""Every number the intelligence layers apply (Phase 12).

The same rule as `core/clinical.py` and `core/ops.py`: the modules under
`app/intelligence/` contain arithmetic and plumbing, and **no policy literal**.
Changing how big an upload may be, or when a page counts as having a text layer,
is a one-line edit here.

This module imports nothing from the application, so it can be read (and
tested) without a database, a settings object or a model.

Grows stage by stage. Stage 1 (document ingestion) is below; the later layers
add their own sections.
"""

from __future__ import annotations

from typing import Final

# --------------------------------------------------------------------------
# Layer 1a — document ingestion
# --------------------------------------------------------------------------

#: ASSUMED — a 30-page scanned discharge summary at phone-camera quality.
DOCUMENT_MAX_BYTES: Final = 15 * 1024 * 1024

#: ASSUMED — longer than any lab report or prescription; short enough that one
#: upload can't hold the OCR worker for an afternoon.
DOCUMENT_MAX_PAGES: Final = 30

#: What Pillow must decode an image upload as. Never the client's Content-Type.
DOCUMENT_IMAGE_FORMATS: Final[frozenset[str]] = frozenset({"JPEG", "PNG", "WEBP"})

#: Document photos are kept far larger than dose photos (1600 px): a
#: prescription has to stay legible to OCR, not just recognisable to a person.
DOCUMENT_IMAGE_MAX_EDGE_PX: Final = 3000
DOCUMENT_IMAGE_QUALITY: Final = 92

#: A PDF counts as one only if this marker appears in its first KiB, which is
#: where the spec allows it. Anything else is not a PDF, whatever it is called.
PDF_MAGIC: Final = b"%PDF-"
PDF_MAGIC_WINDOW: Final = 1024

#: ASSUMED — a page whose text layer yields fewer characters than this is a
#: scan with, at most, a stray page number on it, and goes to OCR instead.
TEXT_LAYER_MIN_CHARS: Final = 50

#: Rendering resolution for a scanned PDF page sent to OCR. 200 dpi keeps
#: handwriting legible; the edge cap stops an A0 drawing becoming 9000 px.
RENDER_DPI: Final = 200
RENDER_MAX_EDGE_PX: Final = 3000

#: Display title cap. The original filename is a string somebody else chose.
DOCUMENT_TITLE_MAX: Final = 120
DOCUMENT_DEFAULT_TITLE: Final = "Document"

#: The worker's cadence, and when a document stuck in `extracting` is presumed
#: abandoned by a crashed process and picked up again.
WORKER_INTERVAL_SECONDS: Final = 30
EXTRACTION_STALE_MINUTES: Final = 10
EXTRACTION_MAX_ATTEMPTS: Final = 3

#: A nurse may upload only from a visit that is in progress, and never from a
#: check-in the geofence placed away from the home. `unavailable` (no GPS fix)
#: is allowed on purpose: a weak signal must not block a prescription photo.
#: Stored as the enum's value so this module stays import-free.
NURSE_UPLOAD_BLOCKED_LOCATIONS: Final[frozenset[str]] = frozenset({"out_of_range"})

#: The instruction sent with every page image. Chandra is trained to transcribe;
#: the prompt only asks it to keep the layout that makes a lab table a table.
OCR_PROMPT: Final = (
    "Transcribe every piece of text on this page exactly as written, including "
    "handwriting. Preserve tables as markdown tables and keep the reading order. "
    "Do not summarise, correct, translate or add anything."
)
OCR_MAX_TOKENS: Final = 4096

# --------------------------------------------------------------------------
# Layer 1a — facts and verification (Stage 2)
# --------------------------------------------------------------------------

#: Column headers that identify a lab table's columns. Matched case-insensitively
#: as substrings, so "Test Name", "Observed Value" and "Biological Ref. Interval"
#: all land. Order inside each tuple does not matter.
TABLE_NAME_HEADERS: Final[tuple[str, ...]] = ("test", "investigation", "parameter", "analyte", "description", "name")
TABLE_RESULT_HEADERS: Final[tuple[str, ...]] = ("result", "value", "observed", "reading")
TABLE_UNIT_HEADERS: Final[tuple[str, ...]] = ("unit",)
TABLE_REFERENCE_HEADERS: Final[tuple[str, ...]] = ("reference", "ref", "range", "normal", "interval", "biological")

#: The LLM extraction call. A page of a lab report is a few hundred tokens of
#: JSON out; the timeout is generous because this runs in the worker, not in a
#: request anyone is waiting on.
EXTRACTION_TIMEOUT_S: Final = 30.0
EXTRACTION_MAX_TOKENS: Final = 2000
#: The page text sent to the model is capped: a 30-page discharge summary is
#: extracted page by page, never as one prompt.
EXTRACTION_MAX_PAGE_CHARS: Final = 12_000
#: A runaway answer is truncated rather than trusted.
EXTRACTION_MAX_FACTS_PER_PAGE: Final = 40

#: Field limits, shared by extraction, the admin edit form and the schema.
FACT_LABEL_MAX: Final = 120
FACT_VALUE_MAX: Final = 200
FACT_UNIT_MAX: Final = 30
FACT_QUOTE_MAX: Final = 300
REJECTION_REASON_MAX: Final = 255

# --------------------------------------------------------------------------
# Layer 1b — summaries (Stage 3)
# --------------------------------------------------------------------------

#: The nurse brief covers everything since the patient's last completed visit.
#: With no completed visit yet, it falls back to this many days, and says so.
BRIEF_FALLBACK_DAYS: Final = 30
BRIEF_MAX_BULLETS: Final = 8
SUMMARY_MAX_BULLETS: Final = 12
#: Admin summary windows, by the key the API accepts.
SUMMARY_WINDOWS_DAYS: Final[dict[str, int]] = {"7d": 7, "30d": 30, "90d": 90}
SUMMARY_DEFAULT_WINDOW: Final = "30d"

#: The fact list is capped so a prompt stays small; the most important kinds
#: (documents, alerts) are gathered first and survive the cap.
FACTS_MAX: Final = 40
#: A nurse note is quoted, never interpreted, and quoted only this far.
NOTE_QUOTE_MAX: Final = 300
#: A bullet longer than this is a model that stopped summarising.
BULLET_MAX_CHARS: Final = 280

#: A change between the first and last reading in the window smaller than this
#: is "steady", not a trend worth a nurse's attention. Per `Vital` attribute.
READING_CHANGE_FLOOR: Final[dict[str, float]] = {
    "systolic_bp": 5.0,
    "blood_glucose": 15.0,
    "spo2": 1.5,
    "heart_rate": 5.0,
    "temperature": 0.5,
    "weight": 1.0,
}

#: The brief is written while a nurse waits on a doorstep; the admin summary
#: while an admin waits on a page. Reasoning models spend tokens before they
#: answer, so the budget is generous and the timeout is not.
SUMMARY_LLM_TIMEOUT_S: Final = 12.0
SUMMARY_LLM_MAX_TOKENS: Final = 1800
#: How many generated briefs are kept in memory, keyed by their exact facts.
SUMMARY_CACHE_SIZE: Final = 256

# --- Ask DoorDoctor (Stage 3d) ---------------------------------------------------
#: Verified document facts the family assistant may quote: this recent, this many.
ASSISTANT_DOCUMENT_DAYS: Final = 90
ASSISTANT_DOCUMENT_FACTS_MAX: Final = 20

#: Words that turn a summary line from "what was recorded, and what to check"
#: into clinical reasoning or a treatment instruction. Naming something to
#: monitor for ("monitor for hypotension") is a nurse's ordinary vocabulary and
#: is allowed; explaining a cause, or telling the nurse to treat or give, isn't. A line containing any of them is rejected, and with
#: it the whole LLM answer: the brief points at things, it doesn't explain them.
#: Matched case-insensitively on word boundaries, so "due to" doesn't catch
#: "due today". A trailing `*` marks a stem: "indicat*" catches "indicates".
SPECULATIVE_PHRASES: Final[tuple[str, ...]] = (
    "may explain", "could explain", "might explain", "explains",
    "may contribute", "could contribute", "contributing to",
    "may be due", "due to", "caused by", "because of",
    "suggest*", "indicat*", "consistent with", "likely", "probabl*",
    "diagnos*", "treat*", "administer*",
)

# --------------------------------------------------------------------------
# Layer 3 — deterioration risk (Stage 4)
# --------------------------------------------------------------------------

#: The question the score answers: "will this patient raise a warning-or-worse
#: alert in the next N days?" The label in training and the horizon stored on
#: every `RiskScore` row both come from here.
RISK_HORIZON_DAYS: Final = 7
#: Alert severities that count as the event. `info` is a notice, not an event.
RISK_EVENT_SEVERITIES: Final[frozenset[str]] = frozenset({"warning", "critical"})

#: Tiers are set by capacity, not by a fixed probability cutoff: if admins can
#: follow up on N patients a week, "high" must mean N patients. (Decision 6.)
RISK_HIGH_SHARE: Final = 0.10
RISK_MEDIUM_SHARE: Final = 0.20
#: …but never call someone "high" on a probability this low, even when they are
#: in the top slice of a healthy population.
RISK_HIGH_MIN_PROBABILITY: Final = 0.20
RISK_MEDIUM_MIN_PROBABILITY: Final = 0.08

#: Windows the features look back over.
RISK_SHORT_DAYS: Final = 7
RISK_LONG_DAYS: Final = 30
#: `days_since_*` features are capped here, and "never" is encoded as this too.
RISK_DAYS_SINCE_CAP: Final = 90
#: Fewer readings than this in a window → the slope is not computed (0.0).
RISK_MIN_POINTS_FOR_SLOPE: Final = 3

#: The vital measures that get trend features, in order.
RISK_TREND_MEASURES: Final[tuple[str, ...]] = (
    "systolic_bp",
    "blood_glucose",
    "spo2",
    "weight",
    "heart_rate",
)

#: Plain-words names for the top-factor explanation. Keyed by feature name.
RISK_FEATURE_WORDS: Final[dict[str, str]] = {
    "systolic_bp_slope_7": "blood pressure moving over the last week",
    "systolic_bp_slope_30": "blood pressure rising over the last month",
    "systolic_bp_std_30": "blood pressure swinging between readings",
    "systolic_bp_vs_baseline": "blood pressure above the patient's usual",
    "blood_glucose_slope_7": "blood sugar moving over the last week",
    "blood_glucose_slope_30": "blood sugar rising over the last month",
    "blood_glucose_std_30": "blood sugar swinging between readings",
    "blood_glucose_vs_baseline": "blood sugar above the patient's usual",
    "spo2_slope_7": "oxygen level moving over the last week",
    "spo2_slope_30": "oxygen level falling over the last month",
    "spo2_std_30": "oxygen level swinging between readings",
    "spo2_vs_baseline": "oxygen level below the patient's usual",
    "weight_slope_7": "weight changing over the last week",
    "weight_slope_30": "weight changing over the last month",
    "weight_std_30": "weight swinging between readings",
    "weight_vs_baseline": "weight different from the patient's usual",
    "heart_rate_slope_7": "heart rate moving over the last week",
    "heart_rate_slope_30": "heart rate rising over the last month",
    "heart_rate_std_30": "heart rate swinging between readings",
    "heart_rate_vs_baseline": "heart rate different from the patient's usual",
    "out_of_range_share_7": "readings outside the watched range this week",
    "out_of_range_share_30": "readings outside the watched range this month",
    "adherence_7": "medicines taken this week",
    "adherence_30": "medicines taken this month",
    "adherence_change": "medicine-taking falling compared with last month",
    "missed_visits_30": "missed or cancelled visits",
    "days_since_visit": "time since the last completed visit",
    "alerts_7": "alerts in the last week",
    "alerts_30": "alerts in the last month",
    "critical_alerts_30": "critical alerts in the last month",
    "days_since_alert": "a recent alert",
    "mood_screen": "the latest mood screen",
    "safety_score": "a low Safety Score",
    "flagged_document_facts": "out-of-range results in uploaded documents",
    "age": "age",
}

#: The fallback scorer: a hand-weighted logistic over the same features. Every
#: weight is ASSUMED and exists so the layer works with no model file; the row
#: is stamped `rules-v1` so nobody mistakes it for the trained model.
RULES_INTERCEPT: Final = -3.2
RULES_WEIGHTS: Final[dict[str, float]] = {
    "out_of_range_share_7": 2.2,
    "out_of_range_share_30": 1.6,
    "adherence_change_drop": 2.0,   # max(0, -adherence_change)
    "adherence_low_7": 1.4,         # max(0, 0.8 - adherence_7)
    "alerts_7": 0.6,
    "critical_alerts_30": 0.5,
    "recent_alert": 0.9,            # 1 if the last alert was within 3 days
    "missed_visits_30": 0.3,
    "systolic_slope_30": 0.08,      # per mmHg/day, positive only
    "glucose_slope_30": 0.02,       # per mg/dL/day, positive only
    "spo2_vs_baseline_drop": 0.25,  # per point below baseline
    "low_safety_score": 0.8,        # 1 if score < 60
    "positive_mood_screen": 0.4,    # 1 if the latest screen total >= 3
    "flagged_document_facts": 0.3,
}
RULES_MODEL_VERSION: Final = "rules-v1"
RULES_RECENT_ALERT_DAYS: Final = 3
RULES_LOW_SAFETY_SCORE: Final = 60
RULES_ADHERENCE_TARGET: Final = 0.8
RULES_POSITIVE_MOOD_TOTAL: Final = 3

#: How many factors an explanation names.
RISK_TOP_FACTORS: Final = 3

# --- training data (synth.py) and training (train.py) -----------------------
SYNTH_PATIENTS: Final = 500
SYNTH_DAYS: Final = 180
SYNTH_SEED: Final = 12
#: A synthetic patient's trajectory, and how common each is. ASSUMED: a mostly
#: stable cohort with a minority following each route to trouble.
SYNTH_ARCHETYPES: Final[dict[str, float]] = {
    "stable": 0.45,
    "slow_decline": 0.20,
    "non_adherence": 0.15,
    "acute": 0.08,
    "recovery": 0.12,
}
#: Scoring dates are sampled every this many days, from day `RISK_LONG_DAYS`.
TRAIN_SAMPLE_EVERY_DAYS: Final = 3
#: Patients whose ids are in the last share are the held-out test set, and rows
#: dated in the last share of days are *also* held out (split by patient and by
#: time, so neither leaks).
TRAIN_TEST_PATIENT_SHARE: Final = 0.25
TRAIN_TEST_DAY_SHARE: Final = 0.25
#: Capacity used for precision@k in the evaluation, as a share of the cohort.
EVAL_CAPACITY_SHARE: Final = 0.10

RISK_MODEL_FILENAME: Final = "model-v1.txt"
RISK_MODEL_CARD_FILENAME: Final = "model-card.json"
RISK_MODEL_VERSION: Final = "lgbm-v1"

# --------------------------------------------------------------------------
# Layer 2 -- caseloads and routes (Stage 5)
# --------------------------------------------------------------------------

#: ASSUMED -- a home visit's length, travel excluded. Workload is visits x this.
VISIT_DURATION_MIN: Final = 45
#: Visits per month used for a patient with no visit history and no plan quota.
DEFAULT_VISITS_PER_MONTH: Final = 4
#: A patient's monthly visit count is read from this much recent history.
WORKLOAD_HISTORY_DAYS: Final = 30
#: "Their nurse" is whoever completed the most of their visits this far back.
CONTINUITY_HISTORY_DAYS: Final = 60

#: Straight-line distance is multiplied by this to stand in for roads (ASSUMED
#: for Bangalore). Used whenever no routing server is configured or it is down.
DETOUR_FACTOR: Final = 1.35
#: Average urban speed used to turn road kilometres into minutes (ASSUMED).
TRAVEL_SPEED_KMH: Final = 20.0

# --- caseload proposals ---
#: Each nurse's minutes may differ from the zone average by this share.
CASELOAD_TOLERANCE: Final = 0.15
#: The tolerance is doubled up to this many times if no assignment fits.
CASELOAD_RELAX_STEPS: Final = 3
#: Cost, in km, of moving a patient away from their current nurse.
CONTINUITY_PENALTY_KM: Final = 2.0
CASELOAD_MAX_ITERATIONS: Final = 20
CASELOAD_SOLVER_SECONDS: Final = 10.0
#: Distances go into the solver as integers: metres.
#: DBSCAN baseline neighbourhood (km) and minimum cluster size.
DBSCAN_EPS_KM: Final = 3.0
DBSCAN_MIN_SAMPLES: Final = 2

# --- route proposals ---
#: A visit may start this long before or after its booked time.
ROUTE_WINDOW_MIN: Final = 30
#: High-risk patients get a tighter window and can never be dropped.
ROUTE_WINDOW_HIGH_RISK_MIN: Final = 15
#: Soft cost (minutes of travel) of giving a visit to a nurse who is not the
#: patient's home nurse.
ROUTE_CONTINUITY_PENALTY_MIN: Final = 10
#: Cost of leaving a visit out. Large enough that the solver tries everything
#: else first; high-risk visits get no option to be dropped at all.
ROUTE_DROP_PENALTY: Final = 100_000
ROUTE_SOLVER_SECONDS: Final = 5
#: Slack so a nurse may wait for a window to open.
ROUTE_MAX_WAIT_MIN: Final = 60
ROUTE_DAY_MIN: Final = 24 * 60

PROPOSAL_NOTE_MAX: Final = 255
