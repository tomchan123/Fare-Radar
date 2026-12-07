import { describe, expect, it } from 'vitest'
import { calendarWeeks, shiftDay, shiftMonth } from './calendar'

describe('travel date calendar', () => {
  it('uses Monday-first weeks and includes the leap day', () => {
    const weeks = calendarWeeks('2028-02-10')
    expect(weeks[0].slice(0, 2)).toEqual([null, '2028-02-01'])
    expect(weeks.flat().filter(Boolean)).toHaveLength(29)
    expect(weeks.at(-1)?.[1]).toBe('2028-02-29')
  })

  it('clamps keyboard month changes and crosses calendar year boundaries', () => {
    expect(shiftMonth('2027-01-31', 1)).toBe('2027-02-28')
    expect(shiftMonth('2028-01-31', 1)).toBe('2028-02-29')
    expect(shiftDay('2026-12-31', 1)).toBe('2027-01-01')
    expect(shiftDay('2027-01-01', -1)).toBe('2026-12-31')
  })
})
