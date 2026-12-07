import { KeyboardEvent, useEffect, useId, useState } from 'react'
import { Airport, request } from './api'

type Props = {
  label: string
  airport: Airport | null
  exclude?: string
  onChange: (airport: Airport | null) => void
  invalid: boolean
}

export default function AirportPicker({ label, airport, exclude, onChange, invalid }: Props) {
  const id = useId()
  const [text, setText] = useState('')
  const [focused, setFocused] = useState(false)
  const [active, setActive] = useState(-1)
  const [search, setSearch] = useState<{ term: string; airports: Airport[]; failed?: boolean }>({
    term: '', airports: [],
  })
  const term = text.trim()
  const open = focused && !airport && term.length >= 2
  const ready = search.term === term
  const airports = open && ready ? search.airports.filter(item => item.code !== exclude) : []
  const option = airports[active]

  useEffect(() => {
    if (!open) return
    const abort = new AbortController()
    const timer = window.setTimeout(() => {
      const path = '/airports?' + new URLSearchParams({ q: term })
      request<Airport[]>(path, 'GET', undefined, abort.signal).then(items => {
        if (!abort.signal.aborted) setSearch({ term, airports: items })
      }).catch(() => {
        if (!abort.signal.aborted) setSearch({ term, airports: [], failed: true })
      })
    }, 140)
    return () => {
      window.clearTimeout(timer)
      abort.abort()
    }
  }, [term, open])

  useEffect(() => {
    if (option) document.getElementById(id + '-' + option.code)?.scrollIntoView({ block: 'nearest' })
  }, [id, option])

  function choose(item: Airport) {
    setText('')
    setFocused(false)
    setActive(-1)
    onChange(item)
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      setFocused(false)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (!focused && !airport && term.length >= 2) {
        event.preventDefault()
        setFocused(true)
      } else if (open) {
        event.preventDefault()
        if (airports.length) setActive(current => event.key === 'ArrowDown'
          ? (current + 1) % airports.length
          : (current < 0 ? airports.length - 1 : (current - 1 + airports.length) % airports.length))
      }
    } else if (event.key === 'Enter' && open) {
      event.preventDefault()
      const selected = option ?? airports[0]
      if (selected) choose(selected)
    }
  }

  return <div className="airport-picker">
    <label className="trip-field-label" htmlFor={id}>{label}</label>
    <input
      id={id}
      role="combobox"
      aria-autocomplete="list"
      aria-expanded={open}
      aria-controls={open ? id + '-results' : undefined}
      aria-activedescendant={option ? id + '-' + option.code : undefined}
      aria-invalid={invalid || undefined}
      aria-required="true"
      autoComplete="off"
      spellCheck={false}
      placeholder={label === 'From' ? 'Origin airport' : 'Destination airport'}
      maxLength={64}
      value={airport ? [airport.city || airport.name, airport.code].filter(Boolean).join(' · ') : text}
      onFocus={event => {
        setFocused(true)
        if (airport) event.currentTarget.select()
      }}
      onClick={() => setFocused(true)}
      onBlur={() => { setFocused(false); setActive(-1) }}
      onChange={event => {
        setText(event.currentTarget.value)
        onChange(null)
        setActive(-1)
        setFocused(true)
      }}
      onKeyDown={onKeyDown}
    />
    {open && <div className="airport-results">
      <ul id={id + '-results'} role="listbox" aria-label={label + ' airport suggestions'}>
        {airports.map((item, index) => <li
          key={item.code}
          id={id + '-' + item.code}
          role="option"
          aria-selected={index === active}
          onMouseMove={() => setActive(index)}
          onMouseDown={event => event.preventDefault()}
          onClick={() => choose(item)}
        >
          <span><strong>{item.city || item.name || item.code}</strong>
            {item.name && item.city && <small>{item.name}{item.country ? ' · ' + item.country : ''}</small>}
          </span>
          <b>{item.code}</b>
        </li>)}
      </ul>
      {!airports.length && <p role="status">{!ready ? 'Searching airports…' : search.failed ? 'Airport search is unavailable. Try again.' : 'No matching airports.'}</p>}
    </div>}
  </div>
}
