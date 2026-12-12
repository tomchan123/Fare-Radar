import { useMemo, useState } from 'react'
import AirlineLogo from './AirlineLogo'
import OfferFilterDrawer, { transferLabel } from './OfferFilterDrawer'
import { OfferResponse, localDate, money, providerName } from './api'
import { FlightFilters, FlightRow, SortKey, carrierLabel, emptyFlightFilters, filterFlights, flightRows } from './flightTable'

const pageSize = 10
const sorts: [SortKey, string][] = [
  ['departure', 'Departs'], ['arrival', 'Arrives'], ['duration', 'Duration'],
]

function departureRange(from: string, through: string) {
  if (from && through) {
    const first = localDate(from, 'UTC', false)
    return from === through ? first : `${first} – ${localDate(through, 'UTC', false)}`
  }
  return from ? `From ${localDate(from, 'UTC', false)}` : `Through ${localDate(through, 'UTC', false)}`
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
  const [filters, setFilters] = useState(emptyFlightFilters)
  const [sort, setSort] = useState<{ key: SortKey; descending: boolean }>({ key: 'price', descending: false })
  const [page, setPage] = useState(1)
  const rows = useMemo(() => flightRows(data), [data])
  const carriers = [...new Set([...rows.flatMap(row => row.airlines), ...filters.airlines])]
    .sort((a, b) => carrierLabel(names, a).localeCompare(carrierLabel(names, b)))
  const visible = useMemo(() => filterFlights(rows, filters, sort.key, sort.descending), [rows, filters, sort])
  const pageCount = Math.max(1, Math.ceil(visible.length / pageSize))
  const currentPage = Math.min(page, pageCount)
  const firstRow = (currentPage - 1) * pageSize
  const activeFilters = [
    ...filters.airlines.map(code => ({
      key: code, label: carrierLabel(names, code), remove: { ...filters, airlines: filters.airlines.filter(item => item !== code) },
    })),
    ...[...filters.stops].sort().map(count => ({
      key: count, label: transferLabel(count), remove: { ...filters, stops: filters.stops.filter(item => item !== count) },
    })),
    ...(filters.from || filters.through ? [{
      key: 'dates', label: departureRange(filters.from, filters.through), remove: { ...filters, from: '', through: '' },
    }] : []),
  ]

  function applyFilters(next: FlightFilters) {
    setFilters(next)
    setPage(1)
  }

  function heading(key: SortKey, label: string) {
    const active = sort.key === key
    return <th key={key} scope="col" aria-sort={active ? (sort.descending ? 'descending' : 'ascending') : undefined}>
      <button className="sort-offers" onClick={() => { setSort({ key, descending: active && !sort.descending }); setPage(1) }}>
        {label}<span aria-hidden="true">{active ? (sort.descending ? '↓' : '↑') : '↕'}</span>
      </button>
    </th>
  }

  if (!rows.length) return <p className="muted">No qualifying offers are available for this watch.</p>
  return <>
    <div className="offer-toolbar">
      <OfferFilterDrawer carriers={carriers} names={names} filters={filters} onApply={applyFilters} />
      <p className="offer-count muted" role="status">{visible.length
        ? `Showing ${firstRow + 1}–${Math.min(firstRow + pageSize, visible.length)} of ${visible.length} ${visible.length === 1 ? 'itinerary' : 'itineraries'}`
        : '0 matching itineraries'}</p>
    </div>
    {activeFilters.length > 0 && <div className="offer-active-filters" role="group" aria-label="Active filters">
      {activeFilters.map(filter => <button key={filter.key} className="offer-filter-chip"
        aria-label={`Remove filter for ${filter.label}`} onClick={() => applyFilters(filter.remove)}>
        {filter.label} <span aria-hidden="true">×</span>
      </button>)}
      <button className="quiet" onClick={() => applyFilters(emptyFlightFilters)}>Clear filters</button>
    </div>}
    {visible.length ? <div className="table-wrap" tabIndex={0} role="region" aria-label="Matching offers table">
      <table className="flight-table" aria-label="Matching flights">
        <thead><tr><th scope="col">Airline &amp; flight</th>{sorts.map(([key, label]) => heading(key, label))}
          <th scope="col">Transfers</th>{heading('price', 'Current price')}<th scope="col">Record low</th>
          <th scope="col">7-day price</th><th scope="col">Volatility</th></tr></thead>
        <tbody>{visible.slice(firstRow, firstRow + pageSize).map(row => {
          const { current } = row
          const partial = current.attributes.itinerary_complete === false
          const qualification = [current.stale && 'Stale', current.indicative && 'Indicative', partial && 'Outbound only'].filter(Boolean).join(' · ')
          return <tr key={current.id}>
            <td><div className="flight-airlines">{row.airlines.length ? row.airlines.map(code => <span key={code}><AirlineLogo code={code} />
              {carrierLabel(names, code)}</span>) : 'Unknown airline'}</div>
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
    {pageCount > 1 && <div className="offer-pagination" role="group" aria-label="Matching offers pages">
      <button className="secondary" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>Previous</button>
      <span className="muted">Page {currentPage} of {pageCount}</span>
      <button className="secondary" disabled={currentPage === pageCount} onClick={() => setPage(currentPage + 1)}>Next</button>
    </div>}
    <details className="offer-method"><summary>How fares are compared</summary>
      <p>Times use each airport’s local clock. Time sorting uses the outbound leg. Duration sorting adds the time spent travelling on each leg. The transfer filter uses the leg with the most transfers shown.</p>
      <p>Current price is the lowest latest quote at the best available freshness and quote quality. Record lows and the seven-day trend use recorded non-indicative fares. Volatility is the sample standard deviation of consecutive-day log returns on those daily lows.</p>
    </details>
  </>
}
