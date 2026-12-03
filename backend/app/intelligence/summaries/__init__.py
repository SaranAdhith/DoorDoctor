"""Layer 1b — the same facts, written for each reader (Stage 3).

    facts.py          one numbered list of facts per patient and window, each with its source
    grounding.py      accepts an LLM answer only if every line cites real facts and every
                      number it states is in a fact it cites
    nurse_brief.py    ≤ 8 action-first bullets since the patient's last completed visit
    admin_summary.py  the complete clinical picture, unverified facts included and marked

The family's own words come from Phase 6 and Ask DoorDoctor, which read verified
document facts through `app.models`, not through this package.
"""
