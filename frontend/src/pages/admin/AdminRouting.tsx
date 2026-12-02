import { useState } from 'react'

import { routingApi } from '../../api/routing'
import {
  Badge,
  Button,
  Card,
  Checkbox,
  EmptyState,
  ErrorState,
  Input,
  LoadingScreen,
  Select,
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
import type { RoutingProposal } from '../../types/intelligence'

/**
 * Caseload and route proposals (Phase 12, Layer 2).
 *
 * A proposal changes nothing. Only "Approve" moves anything in the schedule,
 * and the server refuses if the roster or schedule changed since it was made.
 */

const STATUS_TONE = { proposed: 'info', approved: 'good', rejected: 'neutral' } as const

function formatTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—'
}

const METHOD_LABELS: Record<string, string> = {
  current: 'Today',
  plain_kmeans: 'Plain k-means',
  dbscan: 'DBSCAN',
  'capacitated (proposed)': 'This proposal',
}

function Comparison({ proposal }: { proposal: RoutingProposal }) {
  const rows = Object.entries(proposal.metrics.comparison ?? {})
  if (rows.length === 0) return null
  return (
    <TableWrap>
      <Table>
        <THead>
          <TR>
            <TH>Method</TH>
            <TH>Travel (km / month)</TH>
            <TH>Workload gap (min)</TH>
            <TH>Keep their nurse</TH>
            <TH>Left unassigned</TH>
          </TR>
        </THead>
        <TBody>
          {rows.map(([key, m]) => (
            <TR key={key} className={key.startsWith('capacitated') ? 'font-medium' : undefined}>
              <TD>{METHOD_LABELS[key] ?? key}</TD>
              <TD className="tnum">{m.travel_km_per_month}</TD>
              <TD className="tnum">{m.workload_spread_min}</TD>
              <TD className="tnum">{Math.round(m.share_keeping_nurse * 100)}%</TD>
              <TD className="tnum">{m.unassigned}</TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </TableWrap>
  )
}

function CaseloadDetail({ proposal }: { proposal: RoutingProposal }) {
  return (
    <div className="space-y-5">
      <Comparison proposal={proposal} />
      {proposal.metrics.notes?.map((n) => (
        <p key={n} className="text-small text-status-attention">
          {n}
        </p>
      ))}
      <TableWrap>
        <Table>
          <THead>
            <TR>
              <TH>Nurse</TH>
              <TH>Patients now → proposed</TH>
              <TH>Minutes / month now → proposed</TH>
            </TR>
          </THead>
          <TBody>
            {(proposal.nurses ?? []).map((n) => (
              <TR key={n.nurse_id}>
                <TD>{n.name}</TD>
                <TD className="tnum">
                  {n.patients_before} → {n.patients_after}
                </TD>
                <TD className="tnum">
                  {n.minutes_before} → {n.minutes_after}
                </TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </TableWrap>
      {(proposal.changes ?? []).length > 0 && (
        <div>
          <h3 className="mb-2 text-body font-semibold text-text-primary">Changes</h3>
          <ul className="divide-y divide-border-subtle text-small">
            {proposal.changes!.map((c) => (
              <li key={c.patient_id} className="py-2">
                <span className="font-medium">{c.patient_name}</span>:{' '}
                {c.reason ? c.reason : `${c.from ?? 'no nurse'} → ${c.to}`}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function RouteDetail({ proposal }: { proposal: RoutingProposal }) {
  const m = proposal.metrics
  return (
    <div className="space-y-5">
      <p className="text-small text-text-secondary">
        {m.visits} visits, {m.nurses_used} of {m.nurses} nurses used. Travel{' '}
        <span className="tnum font-medium">{m.baseline_km} km</span> today →{' '}
        <span className="tnum font-medium">{m.proposed_km} km</span> proposed. Booked times are not changed.
        {m.unassignable ? ` ${m.unassignable} visit(s) could not be fitted and are listed below.` : ''}
      </p>
      <TableWrap>
        <Table>
          <THead>
            <TR>
              <TH>Nurse</TH>
              <TH>Order</TH>
              <TH>Patient</TH>
              <TH>Arrive</TH>
              <TH>Leg (km)</TH>
              <TH>Was</TH>
            </TR>
          </THead>
          <TBody>
            {(proposal.stops ?? []).map((s) => (
              <TR key={s.visit_id}>
                <TD>{s.nurse ?? <Badge tone="attention">Not placed</Badge>}</TD>
                <TD className="tnum">{s.sequence ?? '—'}</TD>
                <TD>
                  {s.patient_name}
                  {s.reason && <span className="block text-caption text-text-muted">{s.reason}</span>}
                </TD>
                <TD className="tnum">{formatTime(s.eta)}</TD>
                <TD className="tnum">{s.leg_km ?? '—'}</TD>
                <TD>{s.was ?? '—'}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </TableWrap>
    </div>
  )
}

export function AdminRouting() {
  const zones = useAsync<string[]>(() => routingApi.zones(), [])
  const proposals = useAsync<RoutingProposal[]>(() => routingApi.list(), [])
  const toast = useToast()
  const [zone, setZone] = useState('')
  const [date, setDate] = useState(() => new Date(Date.now() + 86_400_000).toISOString().slice(0, 10))
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState<RoutingProposal | null>(null)
  const [moveUpcoming, setMoveUpcoming] = useState(false)

  const chosen = zone || zones.data?.[0] || ''

  async function run(action: () => Promise<RoutingProposal>) {
    setBusy(true)
    try {
      setOpen(await action())
      proposals.reload()
    } catch (error) {
      toast.notify(error instanceof Error ? error.message : 'Could not do that.', 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-h1 font-semibold text-text-primary">Caseloads &amp; routes</h1>
        <p className="text-small text-text-secondary">
          Suggestions for who looks after whom, and the order of a day&apos;s visits. Nothing changes until
          you approve it.
        </p>
      </header>

      <Card title="Make a proposal">
        <div className="flex flex-wrap items-end gap-3">
          <Select label="Zone" value={chosen} onChange={(e) => setZone(e.target.value)} className="w-56">
            {(zones.data ?? []).map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </Select>
          <Button loading={busy} disabled={!chosen} onClick={() => void run(() => routingApi.proposeCaseload(chosen))}>
            Propose caseloads
          </Button>
          <Input label="Day" type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-44" />
          <Button
            variant="subtle"
            loading={busy}
            disabled={!chosen || !date}
            onClick={() => void run(() => routingApi.proposeRoutes(chosen, date))}
          >
            Propose routes
          </Button>
        </div>
      </Card>

      {open && (
        <Card
          title={`${open.kind === 'caseload' ? 'Caseload' : `Routes for ${open.for_date}`} · ${open.zone}`}
          description={`Proposal ${open.id}`}
          action={<Badge tone={STATUS_TONE[open.status]}>{open.status}</Badge>}
        >
          {open.kind === 'caseload' ? <CaseloadDetail proposal={open} /> : <RouteDetail proposal={open} />}
          {open.status === 'proposed' && (
            <div className="mt-5 space-y-3 border-t border-border-subtle pt-4">
              {open.kind === 'caseload' && (
                <Checkbox
                  label="Also move upcoming scheduled visits to the proposed nurse"
                  checked={moveUpcoming}
                  onChange={(e) => setMoveUpcoming(e.target.checked)}
                />
              )}
              <div className="flex gap-2">
                <Button loading={busy} onClick={() => void run(() => routingApi.approve(open.id, moveUpcoming))}>
                  Approve
                </Button>
                <Button variant="ghost" loading={busy} onClick={() => void run(() => routingApi.reject(open.id))}>
                  Reject
                </Button>
              </div>
            </div>
          )}
        </Card>
      )}

      <Card title="Recent proposals" flush>
        {proposals.loading && <LoadingScreen label="Loading proposals" />}
        {proposals.error && <ErrorState message={proposals.error} onRetry={() => proposals.reload()} />}
        {proposals.data?.length === 0 && (
          <EmptyState title="No proposals yet" description="Choose a zone and propose a caseload or a day's routes." />
        )}
        {proposals.data && proposals.data.length > 0 && (
          <ul className="divide-y divide-border-subtle px-5">
            {proposals.data.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-3 py-3 text-small">
                <button
                  type="button"
                  className="text-left font-medium text-brand-700 hover:underline"
                  onClick={() => void run(() => routingApi.get(p.id))}
                >
                  {p.kind === 'caseload' ? 'Caseload' : `Routes ${p.for_date}`} · {p.zone}
                </button>
                <Badge tone={STATUS_TONE[p.status]}>{p.status}</Badge>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
