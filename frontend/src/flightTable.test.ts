import { describe, expect, it } from 'vitest'
import { Offer, OfferResponse, Segment } from './api'
import { airlineSeries, carrierLabel, carrierNames, emptyFlightFilters, filterFlights, flightRows } from './flightTable'

function segment(marketing: string, departure: string, arrival: string): Segment {
  return {
    origin: 'ADL', destination: 'SIN', marketing, operating: null, flight_number: marketing + '1',
    departure, arrival, departure_timezone: 'UTC', arrival_timezone: 'UTC',
  }
}

function quote(id: number, price: number, ...segments: Segment[][]): Offer {
  return {
    id, price, segments, provider: 'fixture', currency: 'AUD', seller: null, stale: false,
    indicative: false, fetched_at: '2026-12-12T00:00:00Z', upstream_fetched_at: null,
    booking_url: null, cache_status: 'recent',
    attributes: { checked_bags: null, refundable: null, changeable: null, self_transfer: null, fare_brand: null, fees_complete: null },
  }
}

const direct = segment('QF', '2027-01-01T04:00:00Z', '2027-01-01T06:00:00Z')
const start = segment('SQ', '2027-01-01T02:00:00Z', '2027-01-01T03:00:00Z')
const middle = segment('CX', '2027-01-01T03:30:00Z', '2027-01-01T04:00:00Z')
const end = segment('SQ', '2027-01-01T04:30:00Z', '2027-01-01T05:00:00Z')
const last = segment('SQ', '2027-01-01T05:30:00Z', '2027-01-01T08:00:00Z')
const data: OfferResponse = {
  offers: [quote(1, 300, [direct], [{ ...direct, departure: '2027-01-14T04:00:00Z', arrival: '2027-01-14T06:00:00Z' }]),
    quote(2, 200, [start, middle, end]), quote(3, 400, [start, middle, end, last]), quote(4, 100, [middle, end])],
  flight_table: {
    flights: [1, 2, 3, 4].map(id => ({ offer_ids: [id], lowest_price: 100, volatility: null, week: [null, 100] })),
    week_dates: ['2026-12-11', '2026-12-12'],
    airlines: [
      { code: 'QF', name: 'Qantas', partial: false, days: [['2026-12-12', 120]] },
      { code: 'SQ', name: 'Singapore Airlines', partial: true, days: [['2026-12-11', 100]] },
    ],
  },
  coverage: [], complete: true, unsearched: 0, mode: 'real', baseline: null,
}

describe('matching flights', () => {
  const rows = flightRows(data)
  const ids = (result: typeof rows) => result.map(row => row.current.id)

  it('filters by any selected marketing carrier and the highest transfer count per leg', () => {
    expect(ids(filterFlights(rows, { ...emptyFlightFilters, airlines: ['QF', 'CX'], stops: [0, 3] }, 'price', false))).toEqual([1, 3])
    expect(ids(filterFlights(rows, { ...emptyFlightFilters, airlines: ['SQ'], stops: [1, 2] }, 'price', false))).toEqual([4, 2])
    expect(ids(filterFlights(rows, { ...emptyFlightFilters, airlines: ['SQ'], stops: [0] }, 'price', false))).toEqual([])
  })

  it('sorts each requested field in either direction and excludes the return stay from duration', () => {
    expect(ids(filterFlights(rows, emptyFlightFilters, 'price', false))).toEqual([4, 2, 1, 3])
    expect(ids(filterFlights(rows, emptyFlightFilters, 'departure', true))).toEqual([1, 4, 2, 3])
    expect(ids(filterFlights(rows, emptyFlightFilters, 'arrival', false))).toEqual([2, 4, 1, 3])
    expect(ids(filterFlights(rows, emptyFlightFilters, 'duration', false))).toEqual([4, 2, 1, 3])
    expect(rows[0].duration).toBe(240)
    expect(rows[0].points).toEqual([{ date: '2026-12-12', index: 1, price: 100 }])
  })

  it('filters by the inclusive calendar dates at each outbound airport', () => {
    const localDeparture = { ...direct, departure: '2027-01-01T23:59:00Z', arrival: '2027-01-02T06:00:00Z',
      departure_timezone: 'Australia/Adelaide' }
    const local = flightRows({ ...data, offers: [quote(1, 300, [localDeparture]), ...data.offers.slice(1)] })
    expect(local[0].departureDay).toBe('2027-01-02')
    expect(ids(filterFlights(local, { ...emptyFlightFilters, from: '2027-01-02', through: '2027-01-02' }, 'price', false))).toEqual([1])
    expect(ids(filterFlights(local, { ...emptyFlightFilters, through: '2027-01-01' }, 'price', false))).toEqual([4, 2, 3])
    expect(ids(filterFlights(local, { ...emptyFlightFilters, from: '2027-01-02', airlines: ['CX'] }, 'price', false))).toEqual([])
  })

  it('uses the carrier directory for old records without provider names', () => {
    expect(carrierLabel(new Map(), 'ZL')).toBe('Rex Airlines')
    expect(carrierLabel(new Map([['QF', 'Qantas']]), 'QF')).toBe('Qantas')
    expect(carrierLabel(new Map(), 'ZZ')).toBe('ZZ')
  })

  it('labels and colours each airline series separately', () => {
    const series = airlineSeries(data.flight_table, carrierNames(data))
    expect(series.map(line => line.label)).toEqual(['Qantas · QF', 'Singapore Airlines · SQ (outbound only)'])
    expect(series[0].color).not.toBe(series[1].color)
  })
})
