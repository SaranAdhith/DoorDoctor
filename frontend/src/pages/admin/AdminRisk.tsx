import { RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { riskApi } from '../../api/risk'
import { RiskTierBadge } from '../../components/risk/RiskTierBadge'
import {
  Button,
  Card,
  EmptyState,
  ErrorState,
  LoadingScreen,
  Table,
  TableWrap,
  TBody,
  TD,
  TH,
  THead,
  TR,
  useToast,
} from '../../components/ui'
import { useAsync } from '../../hooks/useAsync'
import type { RiskList, RiskModelCard } from '../../types/intelligence'

/**
 * Who is likely to need attention in the next 7 days (Phase 12, Layer 3).
 *
 * Ranked, with the top reasons in plain words. Tiers are set by the team's
 * capacity (the top slice), not by a fixed cut-off. The honesty note comes from
 * the server with the model card, so it travels with the numbers.
 */
export function AdminRisk() {
  const list = useAsync<RiskList>(() => riskApi.list(), [])
  const model = useAsync<RiskModelCard>(() => riskApi.model(), [])
  const [busy, setBusy] = useState(false)
  const toast = useToast()

  async function recompute() {
    setBusy(true)
    try {
      await riskApi.recompute()
      list.reload()
      model.reload()
    } catch (error) {
      toast.notify(error instanceof Error ? error.message : 'Could not recalculate right now.', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-h1 font-semibold text-text-primary">Risk this week</h1>
          <p className="text-small text-text-secondary">
            Who is most likely to raise an alert in the next 7 days. A prompt for who to check on first,
            not a diagnosis.
          </p>
        </div>
        <Button variant="subtle" icon={<RefreshCw aria-hidden />} loading={busy} onClick={() => void recompute()}>
          Recalculate now
        </Button>
      </header>

      {model.data && (
        <p className="rounded-md border border-border-subtle bg-surface-subtle px-4 py-3 text-small text-text-secondary">
          {model.data.trained_model_loaded ? 'Trained model' : 'Rule-based fallback'} ({model.data.active_version}).{' '}
          {model.data.card?.honesty}
        </p>
      )}

      <Card flush>
        {list.loading && <LoadingScreen label="Loading risk scores" />}
        {list.error && <ErrorState message={list.error} onRetry={() => list.reload()} />}
        {list.data && list.data.items.length === 0 && (
          <EmptyState title="No scores yet" description="Choose Recalculate now to score every active patient." />
        )}
        {list.data && list.data.items.length > 0 && (
          <TableWrap>
            <Table>
              <THead>
                <TR>
                  <TH>Patient</TH>
                  <TH>Tier</TH>
                  <TH>Chance of an alert</TH>
                  <TH>Main reasons</TH>
                </TR>
              </THead>
              <TBody>
                {list.data.items.map((item) => (
                  <TR key={item.patient_id}>
                    <TD>
                      <Link className="font-medium text-brand-700 hover:underline" to={`/admin/patients/${item.patient_id}`}>
                        {item.patient_name ?? `Patient ${item.patient_id}`}
                      </Link>
                    </TD>
                    <TD>
                      <RiskTierBadge tier={item.tier} />
                    </TD>
                    <TD className="tnum">{Math.round(item.probability * 100)}%</TD>
                    <TD>
                      {item.factors.length === 0 ? (
                        <span className="text-text-muted">Nothing stands out</span>
                      ) : (
                        <ul className="space-y-0.5">
                          {item.factors.map((f) => (
                            <li key={f.feature}>{f.text}</li>
                          ))}
                        </ul>
                      )}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </TableWrap>
        )}
      </Card>
    </div>
  )
}
