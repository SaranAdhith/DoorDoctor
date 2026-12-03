import { useState } from 'react'

import type { ClinicalSummary, SummaryFact } from '../../types/intelligence'
import { Badge } from '../ui'

/**
 * Bullets that show their sources (Phase 12, Stage 3).
 *
 * Every bullet cites the facts it was written from. "Sources" opens them under
 * the bullet, so a nurse can see that "BP up" came from two recorded readings
 * and not from the model's imagination. An unverified document fact (admin
 * summary only) is labelled where it appears.
 */

function SourceList({ facts }: { facts: SummaryFact[] }) {
  return (
    <ul className="mt-1 space-y-1 border-l-2 border-border-subtle pl-3">
      {facts.map((fact) => (
        <li key={fact.id} className="text-caption text-text-muted">
          {fact.verified === false && (
            <Badge tone="neutral" className="mr-1">
              unverified
            </Badge>
          )}
          {fact.text.replace(/^\[unverified\]\s*/, '')}
        </li>
      ))}
    </ul>
  )
}

export function SummaryBullets({ summary }: { summary: ClinicalSummary }) {
  const [open, setOpen] = useState<number | null>(null)
  const byId = new Map(summary.facts.map((fact) => [fact.id, fact]))

  if (summary.bullets.length === 0) {
    return <p className="text-small text-text-muted">Nothing recorded {summary.since_label}.</p>
  }

  return (
    <div className="space-y-3">
      <ul className="space-y-2">
        {summary.bullets.map((bullet, index) => {
          const cited = bullet.cites.map((id) => byId.get(id)).filter((f): f is SummaryFact => Boolean(f))
          const flagged = cited.some((f) => f.flagged)
          return (
            <li key={index} className="text-small text-text-primary">
              <div className="flex items-start gap-2">
                <span
                  className={`mt-2 h-1.5 w-1.5 shrink-0 rounded-full ${flagged ? 'bg-status-watch' : 'bg-text-muted'}`}
                  aria-hidden="true"
                />
                <div className="min-w-0">
                  <span>{bullet.text}</span>{' '}
                  <button
                    type="button"
                    className="text-caption text-text-muted underline"
                    aria-expanded={open === index}
                    onClick={() => setOpen(open === index ? null : index)}
                  >
                    {open === index ? 'Hide sources' : `Sources (${cited.length})`}
                  </button>
                  {open === index && <SourceList facts={cited} />}
                </div>
              </div>
            </li>
          )
        })}
      </ul>
      <p className="text-caption text-text-muted">
        {summary.engine === 'llm'
          ? `Written by AI from ${summary.facts.length} recorded facts; every line was checked against its sources.`
          : 'Taken directly from the record.'}{' '}
        {summary.disclaimer}
      </p>
    </div>
  )
}
