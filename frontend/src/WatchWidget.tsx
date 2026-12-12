import { FormEvent, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Airport, Session, Trip, Watch, localDate, request } from './api'
import AirportPicker from './AirportPicker'
import TripCalendar from './TripCalendar'

type Field = 'origin' | 'destination' | 'departure' | 'return'

export default function WatchWidget({ session }: { session: Session }) {
  const [origin, setOrigin] = useState<Airport | null>(null)
  const [destination, setDestination] = useState<Airport | null>(null)
  const [roundTrip, setRoundTrip] = useState(true)
  const [departure, setDeparture] = useState('')
  const [returnDate, setReturnDate] = useState('')
  const [adults, setAdults] = useState(1)
  const [cabin, setCabin] = useState('economy')
  const [digest, setDigest] = useState(false)
  const [picking, setPicking] = useState<'departure' | 'return' | null>(null)
  const [invalid, setInvalid] = useState<Field | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const navigate = useNavigate()
  const departureButton = useRef<HTMLButtonElement>(null)
  const returnButton = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef<'departure' | 'return' | null>(null)

  useEffect(() => {
    if (!picking && restoreFocus.current) {
      const trigger = restoreFocus.current === 'departure' ? departureButton : returnButton
      trigger.current?.focus()
      restoreFocus.current = null
    }
  }, [picking])

  function dismissCalendar() {
    restoreFocus.current = picking
    setPicking(null)
  }

  function clearError() {
    setInvalid(null)
    setError('')
  }

  function dateSelected(value: string) {
    clearError()
    if (picking === 'return') {
      setReturnDate(value)
      dismissCalendar()
    } else {
      setDeparture(value)
      const retainedReturn = returnDate && returnDate >= value
      if (!retainedReturn) setReturnDate('')
      if (roundTrip && !retainedReturn) setPicking('return')
      else dismissCalendar()
    }
  }

  const trip: Trip = {
    origin: origin?.code ?? '',
    destination: destination?.code ?? '',
    departure,
    return_date: roundTrip && returnDate ? returnDate : null,
    adults,
    children: 0,
    infants: 0,
    cabin,
    currency: session.currency,
    market: 'AU',
  }

  async function createWatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const missing: Field | null = !origin ? 'origin' : !destination ? 'destination'
      : !departure ? 'departure' : roundTrip && !returnDate ? 'return' : null
    if (missing) {
      setInvalid(missing)
      setError({
        origin: 'Select a departure airport from the suggestions.',
        destination: 'Select a destination airport from the suggestions.',
        departure: 'Choose a departure date.',
        return: 'Choose a return date.',
      }[missing])
      return
    }
    clearError()
    setBusy(true)
    try {
      const watch = await request<Watch>('/watches', 'POST', { request: trip, rules: { digest } })
      navigate('/watches/' + watch.id)
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <section className="watch-hero" aria-labelledby="watch-widget-title">
    <div className="watch-hero-heading">
      <h1 id="watch-widget-title">Watch a flight</h1>
      <p>Pick your route and dates to start tracking fares.</p>
    </div>
    <form className="watch-widget" onSubmit={createWatch}>
      <fieldset className="trip-types">
        <legend className="sr-only">Trip type</legend>
        <label><input type="radio" name="trip_type" checked={roundTrip}
          onChange={() => { setRoundTrip(true); clearError() }} /><span>Return</span></label>
        <label><input type="radio" name="trip_type" checked={!roundTrip}
          onChange={() => { setRoundTrip(false); clearError() }} /><span>One way</span></label>
      </fieldset>
      <div className="widget-fields">
        <div className="route-fields">
          <AirportPicker label="From" airport={origin} exclude={destination?.code}
            onChange={value => { setOrigin(value); clearError() }} invalid={invalid === 'origin'} />
          <button type="button" className="swap-airports" aria-label="Swap airports" disabled={(!origin && !destination) || busy}
            onClick={() => { setOrigin(destination); setDestination(origin); clearError() }}>⇄</button>
          <AirportPicker label="To" airport={destination} exclude={origin?.code}
            onChange={value => { setDestination(value); clearError() }} invalid={invalid === 'destination'} />
        </div>
        <div className={roundTrip ? 'date-fields' : 'date-fields date-fields-single'}>
          <button ref={departureButton} type="button" className="trip-date" aria-haspopup="dialog"
            aria-invalid={invalid === 'departure' || undefined} onClick={() => setPicking('departure')}>
            <span className="trip-field-label">Depart</span>
            <span className={departure ? '' : 'trip-placeholder'}>{departure ? localDate(departure, undefined, false) : 'Add date'}</span>
          </button>
          {roundTrip && <button ref={returnButton} type="button" className="trip-date" aria-haspopup="dialog" disabled={!departure}
            aria-invalid={invalid === 'return' || undefined} onClick={() => setPicking('return')}>
            <span className="trip-field-label">Return</span>
            <span className={returnDate ? '' : 'trip-placeholder'}>{returnDate ? localDate(returnDate, undefined, false) : 'Add date'}</span>
          </button>}
        </div>
      </div>
      {error && <p className="widget-error" role="alert">{error}</p>}
      <div className="widget-footer">
        <div className="widget-preferences">
          <label><span className="sr-only">Adults</span>
            <select value={adults} onChange={event => setAdults(Number(event.currentTarget.value))}>
              {Array.from({ length: 9 }, (_, index) => index + 1).map(count => <option key={count} value={count}>
                {count} {count === 1 ? 'adult' : 'adults'}
              </option>)}
            </select>
          </label>
          <label><span className="sr-only">Cabin</span>
            <select value={cabin} onChange={event => setCabin(event.currentTarget.value)}>
              <option value="economy">Economy</option>
              <option value="premium_economy">Premium economy</option>
              <option value="business">Business</option>
              <option value="first">First</option>
            </select>
          </label>
        </div>
        <div className="widget-actions">
          <Link to="/watches/new" state={{ draft: trip, digest }}>Advanced options</Link>
          <button className="primary" disabled={busy}>{busy ? 'Creating…' : 'Create watch'}</button>
        </div>
      </div>
      <label className="check watch-digest"><input type="checkbox" checked={digest}
        onChange={event => setDigest(event.target.checked)} /> Daily price emails</label>
    </form>
    {picking && <TripCalendar
      key={picking}
      title={picking === 'departure' ? 'Choose departure date' : 'Choose return date'}
      minimum={picking === 'return' ? departure : session.first_travel_date}
      maximum={session.last_travel_date}
      selected={picking === 'departure' ? departure : returnDate}
      departure={departure}
      returnDate={roundTrip ? returnDate : ''}
      onSelect={dateSelected}
      onDismiss={dismissCalendar}
    />}
  </section>
}
