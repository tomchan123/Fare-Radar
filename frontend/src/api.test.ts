import { describe, expect, it } from 'vitest'
import { localDate, money, statusLabel } from './api'

describe('display formatting', () => {
  it('uses currency-specific minor units', () => {
    expect(money(82900, 'AUD')).toMatch(/AUD\s829\.00/)
    expect(money(829, 'JPY')).toMatch(/JPY\s829$/)
    expect(money(null, 'AUD')).toBe('—')
  })

  it('shows flight dates without shifting calendar day', () => {
    expect(localDate('2027-01-25', 'Pacific/Honolulu', false)).toContain('25 Jan')
    expect(statusLabel('SUCCESS_NO_OFFERS')).toBe('Success no offers')
  })
})
