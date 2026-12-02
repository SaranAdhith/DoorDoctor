/** Deterioration risk (Phase 12, Stage 4). Admin only. */

import { api } from './client'
import type { RiskList, RiskModelCard } from '../types/intelligence'

export const riskApi = {
  list: () => api.get<RiskList>('/admin/risk'),
  model: () => api.get<RiskModelCard>('/admin/risk/model'),
  recompute: () => api.post<{ scored: number; model_version: string }>('/admin/risk/recompute'),
}
