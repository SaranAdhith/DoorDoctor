/** The nurse brief and the admin clinical summary (Phase 12, Stage 3). */

import { api } from './client'
import type { ClinicalSummary } from '../types/intelligence'

export const summariesApi = {
  nurseBrief: (visitId: number) => api.get<ClinicalSummary>(`/visits/${visitId}/ai-brief`),
  clinicalSummary: (patientId: number, window = '30d') =>
    api.get<ClinicalSummary>(`/patients/${patientId}/clinical-summary?window=${window}`),
}
