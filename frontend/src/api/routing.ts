/** Caseload and route proposals (Phase 12, Stage 5). Admin only. */

import { api } from './client'
import type { RoutingProposal } from '../types/intelligence'

export const routingApi = {
  zones: () => api.get<string[]>('/admin/routing/zones'),
  list: () => api.get<RoutingProposal[]>('/admin/routing/proposals'),
  get: (id: number) => api.get<RoutingProposal>(`/admin/routing/proposals/${id}`),
  proposeCaseload: (zone: string) => api.post<RoutingProposal>('/admin/routing/caseload-proposals', { zone }),
  proposeRoutes: (zone: string, date: string) =>
    api.post<RoutingProposal>('/admin/routing/route-proposals', { zone, date }),
  approve: (id: number, moveUpcoming: boolean, note?: string) =>
    api.post<RoutingProposal>(`/admin/routing/proposals/${id}/approve`, {
      move_upcoming_visits: moveUpcoming,
      note: note || null,
    }),
  reject: (id: number, note?: string) =>
    api.post<RoutingProposal>(`/admin/routing/proposals/${id}/reject`, { note: note || null }),
}
