import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { RiskTierBadge } from '../components/risk/RiskTierBadge'

describe('RiskTierBadge', () => {
  it.each([
    ['high', 'High risk'],
    ['medium', 'Medium risk'],
    ['low', 'Low risk'],
  ] as const)('labels the %s tier in words, not only colour', (tier, text) => {
    render(<RiskTierBadge tier={tier} />)
    expect(screen.getByText(text)).toBeInTheDocument()
  })
})
