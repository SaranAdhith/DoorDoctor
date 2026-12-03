/**
 * Phase 12 — the intelligence layers.
 *
 * Kept out of `types/index.ts` so the layers stay a separable surface on the
 * frontend too: nothing that predates Phase 12 imports from this file.
 */

export type DocumentStatus =
  | 'uploaded'
  | 'extracting'
  | 'extracted'
  | 'needs_manual'
  | 'verified'
  | 'rejected'
  | 'failed'

export type DocumentType =
  | 'lab_report'
  | 'prescription'
  | 'discharge_summary'
  | 'imaging_report'
  | 'other'
  | 'unknown'

export type PageMethod = 'text_layer' | 'ocr' | 'none'

export interface DocumentFile {
  /** Relative to the API base. Fetched with the bearer token, never linked to. */
  url: string
  content_type: string
  size_bytes: number
}

export interface MedicalDocument {
  id: number
  patient_id: number
  visit_id: number | null
  title: string
  doc_type: DocumentType
  document_date: string | null
  status: DocumentStatus
  /** Family-readable, written by the server. */
  status_label: string
  page_count: number | null
  uploader_role: 'family' | 'nurse' | 'admin'
  uploaded_by_name: string | null
  uploaded_by_me: boolean
  created_at: string
  extracted_at: string | null
  verified_at: string | null
  file: DocumentFile | null
  can_delete: boolean
  /** Facts a person put in the record; 0 until the document is verified. */
  facts_in_record: number
  /** Admin only. */
  error?: string | null
  attempts?: number
  pages_needing_manual_entry?: number[]
  facts_total?: number
  facts_pending?: number
}

export interface DocumentPageText {
  page_no: number
  method: PageMethod
  engine: string | null
  char_count: number
  elapsed_ms: number | null
  text: string
}

/** `pages` is present for admins only — unverified machine text goes nowhere else. */
export interface MedicalDocumentDetail extends MedicalDocument {
  pages?: DocumentPageText[]
  /** Admins: every fact. Others: decided facts of a verified document only. */
  facts: ExtractedFact[]
}

export interface DocumentUploadOptions {
  title?: string
  docType?: DocumentType
}

// --- Stage 2: facts and verification -----------------------------------------

export type FactKind =
  | 'lab_value'
  | 'vital_sign'
  | 'medication'
  | 'diagnosis'
  | 'allergy'
  | 'instruction'
  | 'other'

export type FactStatus = 'proposed' | 'confirmed' | 'edited' | 'rejected' | 'added'

export type FactSource = 'table' | 'llm' | 'manual'

export interface ExtractedFact {
  id: number
  page_no: number | null
  kind: FactKind
  label: string
  value_text: string
  value_num: number | null
  unit: string
  ref_low: number | null
  ref_high: number | null
  /** `null` when there's no number or no range to compare it with. */
  out_of_range: boolean | null
  observed_on: string | null
  status: FactStatus
  /** Admin only. */
  source?: FactSource
  source_quote?: string
  original?: Partial<Record<'kind' | 'label' | 'value_text' | 'unit', string>> & {
    value_num?: number | null
    ref_low?: number | null
    ref_high?: number | null
  } | null
  reviewed_at?: string | null
}

export interface FactFields {
  kind?: FactKind
  label?: string
  value_text?: string
  value_num?: number | null
  unit?: string
  ref_low?: number | null
  ref_high?: number | null
  observed_on?: string | null
  page_no?: number | null
}

export type FactAction = 'confirm' | 'edit' | 'reject' | 'reopen'

// --- Stage 3: briefs and summaries ------------------------------------------------

export interface SummaryFact {
  id: string
  kind: 'document' | 'alert' | 'medication_change' | 'doses' | 'reading' | 'trend' | 'visit'
  text: string
  source: Record<string, unknown>
  /** `false` marks an unverified document proposal (admin summary only). */
  verified: boolean | null
  flagged: boolean
}

export interface SummaryBullet {
  text: string
  cites: string[]
}

export interface ClinicalSummary {
  since: string
  /** e.g. "since the last visit on 3 Nov". */
  since_label: string
  /** `llm`: written by the model and passed the grounding check. `deterministic`: the facts themselves. */
  engine: 'llm' | 'deterministic'
  bullets: SummaryBullet[]
  facts: SummaryFact[]
  disclaimer: string
  visit_id?: number
  patient_id: number
  window?: string
  /** Nurse brief only: how closely to look this week. No probability, no reasons. */
  risk_tier?: RiskTier | null
}

// --- Stage 4: deterioration risk -------------------------------------------------

export type RiskTier = 'low' | 'medium' | 'high'

export interface RiskFactor {
  feature: string
  text: string
  contribution: number
}

export interface RiskItem {
  id: number
  patient_id: number
  patient_name?: string
  calculated_at: string
  horizon_days: number
  probability: number
  tier: RiskTier
  model_version: string
  factors: RiskFactor[]
}

export interface RiskList {
  calculated_at: string | null
  model_version: string
  items: RiskItem[]
}

export interface RiskModelCard {
  active_version: string
  trained_model_loaded: boolean
  card: { question: string; honesty: string } | null
}

// --- Stage 5: caseload and route proposals --------------------------------------

export type ProposalStatus = 'proposed' | 'approved' | 'rejected'

export interface CaseloadMetrics {
  travel_km_per_month: number
  workload_spread_min: number
  share_keeping_nurse: number
  unassigned: number
}

export interface RoutingProposal {
  id: number
  kind: 'caseload' | 'route'
  zone: string
  for_date: string | null
  status: ProposalStatus
  created_at: string
  decided_at: string | null
  note: string | null
  /** Caseload: counts and `comparison`. Route: visit counts and km before/after. */
  metrics: {
    patients?: number
    nurses?: number
    moves?: number
    needs_location?: number
    feasible?: boolean
    notes?: string[]
    comparison?: Record<string, CaseloadMetrics>
    visits?: number
    nurses_used?: number
    unassignable?: number
    reassigned?: number
    baseline_km?: number
    proposed_km?: number
    distance?: string
  }
  nurses?: {
    nurse_id: number
    name: string | null
    patients_before: number
    patients_after: number
    minutes_before: number
    minutes_after: number
  }[]
  changes?: { patient_id: number; patient_name: string | null; from: string | null; to: string | null; reason: string | null }[]
  stops?: {
    visit_id: number
    patient_name: string | null
    nurse: string | null
    was: string | null
    sequence: number | null
    eta: string | null
    leg_km: number | null
    reason: string | null
  }[]
}
