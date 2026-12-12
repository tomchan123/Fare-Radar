import { useMemo, useState } from 'react'
import { OfferResponse, localDate, money, providerName } from './api'
import { FlightRow, SortKey, filterFlights, flightRows } from './flightTable'

const sorts: [SortKey, string][] = [
  ['departure', 'Departs'], ['arrival', 'Arrives'], ['duration', 'Duration'],
]

function AirlineLogo({ code }: { code: string }) {
  const [failed, setFailed] = useState(false)
  return failed || code === 'ZZ' || !/^[A-Z0-9]{2}$/.test(code)
    ? <span className="airline-mark" aria-hidden="true">{code}</span>
    : <img className="airline-mark" alt="" width="26" height="26" loading="lazy" referrerPolicy="no-referrer"
      src={`https://www.gstatic.com/flights/airline_logos/70px/${code}.png`} onError={() => setFailed(true)} />
}

function Sparkline({ points, currency }: { points: FlightRow['points']; currency: string }) {
  if (!points.length) return <span className="muted">No quotes</span>
  const low = Math.min(...points.map(point => point.price))
  const high = Math.max(...points.map(point => point.price))
  const line = points.map(({ index, price }) => [4 + index * 14, high === low ? 16 : 28 - 24 * (price - low) / (high - low)])
  const description = points.map(point => `${localDate(point.date, 'UTC', false)} ${money(point.price, currency)}`).join(', ')
  return <svg className="offer-sparkline" viewBox="0 0 92 32" role="img" aria-label={description}>
    <title>{description}</title>
    <polyline points={line.map(point => point.join(',')).join(' ')} fill="none" stroke="currentColor" strokeWidth="1.75" />
    {line.map(([x, y]) => <circle key={x} cx={x} cy={y} r="2.25" fill="currentColor" />)}
  </svg>
}

function duration(minutes: number) {
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

function FlightDetails({ row, mode, zone }: { row: FlightRow; mode: string; zone: string }) {
  return <details className="flight-details"><summary>{row.quotes.length === 1 ? '1 quote' : `${row.quotes.length} quotes`}</summary>
    {row.legs.map((leg, index) => <ul key={index}>{leg.segments.map((segment, position) => <li key={position}>
      <strong>{segment.origin} → {segment.destination}</strong> · {segment.flight_number ?? 'Flight number unknown'}
      {' · '}{localDate(segment.departure, segment.departure_timezone)} – {localDate(segment.arrival, segment.arrival_timezone)}
      {segment.operating && segment.operating !== segment.marketing && ' · Operated by ' + segment.operating}
    </li>)}</ul>)}
    <ul className="flight-quotes">{row.quotes.map(quote => <li key={quote.id}>
      <strong>{quote.seller || providerName(quote.provider)} · {money(quote.price, quote.currency)}</strong>
      <div className="muted">{[
        mode === 'demo' ? 'Synthetic' : null, quote.stale ? 'Stale' : null,
        quote.cache_status === 'cached' ? 'Cached' : quote.indicative ? 'Indicative' : null,
        localDate(quote.upstream_fetched_at ?? quote.fetched_at, zone),
        quote.attributes.checked_bags == null ? 'Checked bags unknown' : `${quote.attributes.checked_bags} checked bags`,
        quote.attributes.fees_complete ? 'Fees included' : 'Fee coverage unknown',
      ].filter(Boolean).join(' · ')}</div>
      {quote.booking_url && <a href={quote.booking_url} target="_blank" rel="noopener noreferrer">Open booking link ↗</a>}
    </li>)}</ul>
  </details>
}

export default function MatchingOffers({ data, names, zone }: { data: OfferResponse; names: Map<string, string>; zone: string }) {
  const [airlines, setAirlines] = useState<string[]>([])
  const [stops, setStops] = useState<number[]>([])
  const [sort, setSort] = useState<{ key: SortKey; descending: boolean }>({ key: 'price', descending: false })
  const rows = useMemo(() => flightRows(data), [data])
  const carriers = [...new Set(rows.flatMap(row => row.airlines))].sort()
  const selected = airlines.filter(code => carriers.includes(code))
  const visible = filterFlights(rows, selected, stops, sort.key, sort.descending)
  function heading(key: SortKey, label: string) {
    const active = sort.key === key
    return <th key={key} scope="col" aria-sort={active ? (sort.descending ? 'descending' : 'ascending') : undefined}>
      <button className="sort-offers" onClick={() => setSort({ key, descending: active && !sort.descending })}>
        {label}<span aria-hidden="true">{active ? (sort.descending ? '↓' : '↑') : '↕'}</span>
      </button>
    </th>
  }

  if (!rows.length) return <p className="muted">No qualifying offers are available for this watch.</p>
  return <>
    <div className="offer-filters">
      <fieldset><legend>Airlines</legend><div>
        {carriers.map(code => <label key={code}><input type="checkbox" checked={selected.includes(code)}
          onChange={event => setAirlines(event.target.checked ? [...selected, code] : selected.filter(item => item !== code))} />
          {names.get(code) ?? code}</label>)}
        {!carriers.length && <span className="muted">Airline unavailable</span>}
      </div></fieldset>
      <fieldset><legend>Transfers per leg</legend><div>
        {[0, 1, 2, 3].map(count => <label key={count}><input type="checkbox" checked={stops.includes(count)}
          onChange={event => setStops(event.target.checked ? [...stops, count] : stops.filter(item => item !== count))} />
          {count === 3 ? '3+' : count}</label>)}
      </div></fieldset>
      {(selected.length > 0 || stops.length > 0) && <button className="secondary" onClick={() => { setAirlines([]); setStops([]) }}>Clear filters</button>}
    </div>
    <p className="offer-count muted" role="status">{visible.length} of {rows.length} {rows.length === 1 ? 'itinerary' : 'itineraries'}</p>
    {visible.length ? <div className="table-wrap" tabIndex={0} role="region" aria-label="Matching offers table">
      <table className="flight-table" aria-label="Matching flights">
        <thead><tr><th scope="col">Airline &amp; flight</th>{sorts.map(([key, label]) => heading(key, label))}
          <th scope="col">Transfers</th>{heading('price', 'Current price')}<th scope="col">Record low</th>
          <th scope="col">7-day price</th><th scope="col">Volatility</th></tr></thead>
        <tbody>{visible.map(row => {
          const { current } = row
          const partial = current.attributes.itinerary_complete === false
          const qualification = [current.stale && 'Stale', current.indicative && 'Indicative', partial && 'Outbound only'].filter(Boolean).join(' · ')
          return <tr key={current.id}>
            <td><div className="flight-airlines">{row.airlines.length ? row.airlines.map(code => <span key={code}><AirlineLogo code={code} />
              {names.get(code) ?? code}</span>) : 'Unknown airline'}</div>
              {row.legs.map((leg, index) => <div className="flight-route" key={index}>
                <strong>{leg.first.origin} → {leg.last.destination}</strong>
                <span className="muted">{leg.segments.map(segment => segment.flight_number ?? 'Unknown flight').join(' · ')}</span>
              </div>)}
              {partial && current.requested_return && <div className="muted">Return requested {localDate(current.requested_return, 'UTC', false)}</div>}
              <FlightDetails row={row} mode={data.mode} zone={zone} />
            </td>
            <td>{row.legs.map((leg, index) => <div className="flight-leg-value" key={index}>{localDate(leg.first.departure, leg.first.departure_timezone)}</div>)}</td>
            <td>{row.legs.map((leg, index) => <div className="flight-leg-value" key={index}>{localDate(leg.last.arrival, leg.last.arrival_timezone)}</div>)}</td>
            <td>{row.legs.map((leg, index) => <div className="flight-leg-value" key={index}>{duration(leg.minutes)}</div>)}</td>
            <td>{row.legs.map((leg, index) => <div className="flight-leg-value" key={index}>{leg.stops ? leg.stops : 'Direct'}</div>)}</td>
            <td><strong>{money(current.price, current.currency)}</strong>
              {qualification && <div className="muted">{qualification}</div>}</td>
            <td>{money(row.lowest_price, current.currency)}</td>
            <td><Sparkline points={row.points} currency={current.currency} /></td>
            <td>{row.volatility == null ? <span title="At least two consecutive-day returns are needed">—</span>
              : new Intl.NumberFormat('en-AU', { style: 'percent', maximumFractionDigits: 1 }).format(row.volatility)}</td>
          </tr>
        })}</tbody>
      </table>
    </div> : <p>No flights match the selected filters.</p>}
    <details className="offer-method"><summary>How fares are compared</summary>
      <p>Times use each airport’s local clock. Time sorting uses the outbound leg. Duration sorting adds the time spent travelling on each leg. The transfer filter uses the leg with the most transfers shown.</p>
      <p>Current price is the lowest latest quote at the best available freshness and quote quality. Record lows and the seven-day trend use recorded non-indicative fares. Volatility is the sample standard deviation of consecutive-day log returns on those daily lows.</p>
    </details>
  </>
}
