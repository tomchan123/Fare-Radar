import { KeyboardEvent, useEffect, useId, useRef, useState } from 'react'
import { calendarWeeks, mondayOffset, shiftDay, shiftMonth } from './calendar'

const monthTitle = new Intl.DateTimeFormat('en-AU', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const dayTitle = new Intl.DateTimeFormat('en-AU', { dateStyle: 'full', timeZone: 'UTC' })
const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

type Props = {
  title: string
  minimum: string
  maximum: string
  selected: string
  departure: string
  returnDate: string
  onSelect: (value: string) => void
  onDismiss: () => void
}

export default function TripCalendar({ title, minimum, maximum, selected, departure, returnDate, onSelect, onDismiss }: Props) {
  const titleId = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const currentDay = useRef<HTMLButtonElement>(null)
  const focusDay = useRef(true)
  const [cursor, setCursor] = useState(selected >= minimum && selected <= maximum ? selected : minimum)

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  useEffect(() => {
    if (focusDay.current) currentDay.current?.focus()
    focusDay.current = false
  }, [cursor])

  function move(value: string, focus: boolean) {
    const next = value < minimum ? minimum : value > maximum ? maximum : value
    if (next !== cursor) {
      focusDay.current = focus
      setCursor(next)
    }
  }

  function navigate(event: KeyboardEvent<HTMLButtonElement>) {
    const offsets: Record<string, number> = {
      ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7,
      Home: -mondayOffset(cursor), End: 6 - mondayOffset(cursor),
    }
    if (event.key in offsets) {
      event.preventDefault()
      move(shiftDay(cursor, offsets[event.key]), true)
    } else if (event.key === 'PageUp' || event.key === 'PageDown') {
      event.preventDefault()
      move(shiftMonth(cursor, (event.key === 'PageUp' ? -1 : 1) * (event.shiftKey ? 12 : 1)), true)
    }
  }

  const month = cursor.slice(0, 7)
  return <dialog ref={dialog} className="trip-calendar" aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onDismiss() }}
    onClick={event => { if (event.target === event.currentTarget) onDismiss() }}
  >
    <div className="calendar-panel">
      <div className="calendar-heading">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="calendar-icon" aria-label="Close calendar" onClick={onDismiss}>×</button>
      </div>
      <div className="calendar-month">
        <button type="button" className="calendar-icon" aria-label="Previous month"
          disabled={month === minimum.slice(0, 7)} onClick={() => move(shiftMonth(cursor, -1), false)}>‹</button>
        <strong aria-live="polite">{monthTitle.format(new Date(cursor))}</strong>
        <button type="button" className="calendar-icon" aria-label="Next month"
          disabled={month === maximum.slice(0, 7)} onClick={() => move(shiftMonth(cursor, 1), false)}>›</button>
      </div>
      <table className="calendar-grid" aria-label={monthTitle.format(new Date(cursor))}>
        <thead><tr>{weekdays.map(day => <th key={day} scope="col" aria-label={day}>{day.slice(0, 2)}</th>)}</tr></thead>
        <tbody>{calendarWeeks(cursor).map((week, index) => <tr key={index}>{week.map((day, weekday) => {
          if (!day) return <td key={weekday} />
          const picked = day === departure || day === returnDate
          const inside = departure && returnDate && day > departure && day < returnDate
          return <td key={day} className={inside ? 'calendar-range' : undefined}>
            <button
              type="button"
              ref={day === cursor ? currentDay : undefined}
              tabIndex={day === cursor ? 0 : -1}
              disabled={day < minimum || day > maximum}
              aria-label={dayTitle.format(new Date(day))}
              aria-pressed={picked}
              className={picked ? 'calendar-selected' : undefined}
              onClick={() => onSelect(day)}
              onKeyDown={navigate}
            >{Number(day.slice(-2))}</button>
          </td>
        })}</tr>)}</tbody>
      </table>
    </div>
  </dialog>
}
