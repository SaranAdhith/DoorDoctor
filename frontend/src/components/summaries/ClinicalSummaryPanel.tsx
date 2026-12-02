import { useState } from 'react'

import { summariesApi } from '../../api/summaries'
import { useAsync } from '../../hooks/useAsync'
import type { ClinicalSummary } from '../../types/intelligence'
import { Card, ErrorState, SegmentedControl, Skeleton } from '../ui'
import { SummaryBullets } from './SummaryBullets'

/**
 * The admin's clinical summary of one patient (Phase 12, Stage 3).
 *
 * Includes facts from documents nobody has checked yet, each marked
 * "unverified" in its sources — the admin is the person who checks them.
 */

const WINDOWS = [
  { value: '7d', label: '7 days' },
  { value: '30d', label: '30 days' },
  { value: '90d', label: '90 days' },
] as const

type Window = (typeof WINDOWS)[number]['value']

export function ClinicalSummaryPanel({ patientId }: { patientId: number }) {
  const [span, setSpan] = useState<Window>('30d')
  const summary = useAsync<ClinicalSummary>(() => summariesApi.clinicalSummary(patientId, span), [patientId, span])
  const unverified = summary.data?.facts.filter((f) => f.verified === false).length ?? 0

  return (
    <Card
      title="Clinical summary"
      description={
        unverified > 0
          ? `${unverified} fact${unverified === 1 ? '' : 's'} from documents not yet checked are included and marked unverified.`
          : 'From visits, readings, medicines, alerts and checked documents.'
      }
      action={
        <SegmentedControl<Window>
          legend="Summary window"
          hideLegend
          options={WINDOWS}
          value={span}
          onChange={setSpan}
        />
      }
    >
      {summary.error ? (
        <ErrorState message={summary.error} onRetry={() => summary.reload()} />
      ) : summary.loading || !summary.data ? (
        <Skeleton className="h-24" />
      ) : (
        <SummaryBullets summary={summary.data} />
      )}
    </Card>
  )
}
