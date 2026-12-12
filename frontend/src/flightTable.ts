import { FlightTable, OfferResponse } from './api'

export type SortKey = 'price' | 'duration' | 'departure' | 'arrival'
export type FlightRow = ReturnType<typeof flightRows>[number]

export function flightRows(data: OfferResponse) {
  const byId = new Map(data.offers.map(offer => [offer.id, offer]))
  return data.flight_table.flights.flatMap(flight => {
    const quotes = flight.offer_ids.map(id => byId.get(id)!)
    const current = quotes[0]
    const legs = current.segments.filter(leg => leg.length).map(leg => {
      const first = leg[0]
      const last = leg[leg.length - 1]
      return {
        first, last, segments: leg, stops: leg.length - 1,
        minutes: Math.round((Date.parse(last.arrival) - Date.parse(first.departure)) / 60_000),
      }
    })
    const outbound = legs[0]
    const days = data.flight_table.week_dates
    const points = flight.week.flatMap((price, index) => price == null ? [] : [{ date: days[index], index, price }])
    return [{
      ...flight, current, quotes, legs, points,
      airlines: [...new Set(legs.flatMap(leg => leg.segments.map(segment => segment.marketing).filter(code => code != null)))],
      stops: legs.length ? Math.max(...legs.map(leg => leg.stops)) : null,
      price: current.price,
      duration: legs.length ? legs.reduce((total, leg) => total + leg.minutes, 0) : null,
      departure: outbound ? Date.parse(outbound.first.departure) : null,
      arrival: outbound ? Date.parse(outbound.last.arrival) : null,
    }]
  })
}

export function carrierNames(data: OfferResponse) {
  const names = new Map<string, string>()
  function add(code: string, name: string | null | undefined) {
    if (name && !names.has(code)) names.set(code, name)
  }
  for (const offer of data.offers) {
    for (const segment of offer.segments.flat()) {
      if (segment.marketing) add(segment.marketing, offer.provider === 'mock' && segment.marketing === 'ZZ' ? 'Demo Air' : segment.airline_name)
    }
  }
  for (const series of data.flight_table.airlines) add(series.code, series.name)
  return names
}

export function filterFlights(rows: FlightRow[], airlines: string[], stops: number[], sort: SortKey, descending: boolean) {
  return rows.filter(row =>
    (!airlines.length || row.airlines.some(code => airlines.includes(code))) &&
    (!stops.length || (row.stops != null && stops.includes(Math.min(row.stops, 3))))
  ).sort((left, right) => {
    const a = left[sort]
    const b = right[sort]
    if (a == null) return b == null ? 0 : 1
    if (b == null) return -1
    return (descending ? b - a : a - b) || left.current.id - right.current.id
  })
}

export function airlineSeries(table: FlightTable, names: Map<string, string>) {
  return table.airlines.map((series, index) => ({
    ...series,
    label: (names.has(series.code) ? `${names.get(series.code)} · ${series.code}` : series.code)
      + (series.partial ? ' (outbound only)' : ''),
    color: `hsl(${Math.round(index * 137.508) % 360} 63% ${index % 2 ? 37 : 42}%)`,
  }))
}
