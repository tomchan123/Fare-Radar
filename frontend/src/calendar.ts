export function shiftDay(value: string, days: number) {
  const date = new Date(value)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

export function shiftMonth(value: string, months: number) {
  const date = new Date(value)
  const day = date.getUTCDate()
  date.setUTCDate(1)
  date.setUTCMonth(date.getUTCMonth() + months)
  const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate()
  date.setUTCDate(Math.min(day, last))
  return date.toISOString().slice(0, 10)
}

export function mondayOffset(value: string) {
  return (new Date(value).getUTCDay() + 6) % 7
}

export function calendarWeeks(month: string) {
  const first = month.slice(0, 7) + '-01'
  const count = Number(shiftDay(shiftMonth(first, 1), -1).slice(-2))
  const offset = mondayOffset(first)
  return Array.from({ length: Math.ceil((count + offset) / 7) }, (_, week) =>
    Array.from({ length: 7 }, (_, weekday) => {
      const day = week * 7 + weekday - offset
      return day < 0 || day >= count ? null : shiftDay(first, day)
    }),
  )
}
