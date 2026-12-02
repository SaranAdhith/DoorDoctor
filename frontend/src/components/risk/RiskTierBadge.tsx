import type { RiskTier } from '../../types/intelligence'
import { Badge, type BadgeTone } from '../ui'

const TONES: Record<RiskTier, BadgeTone> = { high: 'attention', medium: 'watch', low: 'good' }
const LABELS: Record<RiskTier, string> = { high: 'High', medium: 'Medium', low: 'Low' }

/** The tier, and only the tier: it says how closely to look, not why. */
export function RiskTierBadge({ tier }: { tier: RiskTier }) {
  return <Badge tone={TONES[tier]}>{LABELS[tier]} risk</Badge>
}
