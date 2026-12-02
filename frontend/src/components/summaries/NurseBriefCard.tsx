import { summariesApi } from '../../api/summaries'
import { useAsync } from '../../hooks/useAsync'
import type { ClinicalSummary } from '../../types/intelligence'
import { RiskTierBadge } from '../risk/RiskTierBadge'
import { Card, Skeleton } from '../ui'
import { SummaryBullets } from './SummaryBullets'

/**
 * The pre-visit brief on the nurse's visit screen (Phase 12, Stage 3).
 *
 * Self-fetching, and it **hides itself on error**: the existing "Before you
 * knock" card and everything else on the visit screen are exactly as they were
 * if this endpoint is off or failing.
 */
export function NurseBriefCard({ visitId }: { visitId: number }) {
  const brief = useAsync<ClinicalSummary>(() => summariesApi.nurseBrief(visitId), [visitId])

  if (brief.error) return null
  return (
    <Card
      title="Brief"
      description={brief.data ? `What's new ${brief.data.since_label}.` : 'What’s new since the last visit.'}
    >
      {brief.data?.risk_tier && (
        <div className="mb-3">
          <RiskTierBadge tier={brief.data.risk_tier} />
        </div>
      )}
      {brief.loading || !brief.data ? <Skeleton className="h-20" /> : <SummaryBullets summary={brief.data} />}
    </Card>
  )
}
