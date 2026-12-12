export type Session = { email: string; timezone: string; currency: string; mode: string; csrf: string; first_travel_date: string; last_travel_date: string }
export type Airport = { code: string; name: string; city: string; country: string }
export type Trip = {
  origin: string; destination: string; departure: string; return_date: string | null;
  adults: number; children: number; infants: number; cabin: string; currency: string; market: string;
}
export type Filters = {
  include_airlines?: string[]; exclude_airlines?: string[]; include_operating?: string[];
  exclude_operating?: string[]; include_transit?: string[]; exclude_transit?: string[];
  maximum_stops?: number | null; maximum_minutes?: number | null; checked_bags?: number | null;
  departure_from?: string | null; departure_through?: string | null; seller?: string | null;
  refundable?: boolean | null; changeable?: boolean | null; self_transfer?: boolean | null;
  allow_unknown?: boolean;
}
export type Rules = {
  target?: number | null; absolute_change?: number | null; percent_change?: number | null;
  cooldown_hours?: number; hysteresis_percent?: number; initial_target?: boolean;
  historical_low?: boolean; increases?: boolean; digest?: boolean;
  quiet_start?: string | null; quiet_end?: string | null;
}
export type WatchInput = {
  request: Trip; flex_departure: number; flex_return: number;
  filters: Filters; rules: Rules; paused: boolean;
}
export type Watch = {
  id: number; revision: number; request: Omit<WatchInput, 'filters' | 'rules' | 'paused'>;
  filters: Filters; rules: Rules; paused: boolean; unsearched: number;
  next_check?: string; last_success?: string; last_price?: number | null;
}
export type Coverage = {
  target_id: number; provider: string; status: string | null; interval_hours: number | null;
  upstream_fetched_at: string | null; cache_status: string | null; warning: string | null;
  price_insights: { currency: string; lowest_price?: number; typical_price_range?: [number, number] } | null;
  due_at: string; success_at: string | null; stale: boolean; complete: boolean | null; active_job: number | null;
}
export type Segment = {
  origin: string; destination: string; departure: string; arrival: string; marketing: string | null;
  operating: string | null; airline_name?: string | null; flight_number: string | null; departure_timezone: string; arrival_timezone: string;
}
export type Offer = {
  id: number; price: number; currency: string; seller: string | null; provider: string;
  fetched_at: string; stale: boolean; indicative: boolean; segments: Segment[][]; booking_url: string | null;
  upstream_fetched_at: string | null; cache_status: string; requested_return?: string | null;
  attributes: {
    itinerary_complete?: boolean;
    checked_bags: number | null; refundable: boolean | null; changeable: boolean | null;
    self_transfer: boolean | null; fare_brand: string | null; fees_complete: boolean | null;
  };
}
export type OfferResponse = {
  offers: Offer[]; coverage: Coverage[]; complete: boolean; unsearched: number;
  mode: string; baseline: { historic_low: number | null; pending_drop_price: number | null } | null;
  flight_table: FlightTable;
}
export type FlightTable = {
  flights: { offer_ids: number[]; lowest_price: number | null; week: (number | null)[]; volatility: number | null }[];
  week_dates: string[];
  airlines: { code: string; name: string | null; partial: boolean; days: [string, number][] }[];
}
export type History = { id: number; fetched_at: string; price: number | null; status: string; complete: boolean; indicative: boolean; provider: string }
export type Job = { id: number; status: string; attempts: number; scheduled_at: string | null; queue_name: string; search_status: string | null; warning?: string | null }
export type Notification = { id: number; watch_id: number; created_at: string; reasons: string[]; previous: number | null; current: number; currency: string; status: string; attempts: number; error: string | null }
export type Operations = {
  providers: { name: string; paused: boolean; available: boolean; demo: boolean; last_success: string | null; last_error: string | null; searches_today: number; circuit_until: string | null; daily_budget: number;
    fetch_interval_hours: number | null; minimum_fetch_interval_hours: number; minimum_return_fetch_interval_hours: number;
    quota?: { remaining: number; renewal_day: string; scheduled_attempts: number } | null }[];
  disk: { bytes: number; capacity: number; warning: boolean; paused: boolean };
  total_today: number; daily_budget: number;
}

let csrf = ''
export function useCredentials(session: Session | null) {
  csrf = session?.csrf ?? ''
}

export async function request<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/v1' + path, {
    method,
    signal,
    headers: {
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(method !== 'GET' && csrf ? { 'X-CSRF-Token': csrf } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    const fields = result?.error?.fields as Array<{ path: string[]; message: string }> | undefined
    throw new ApiError(response.status, fields?.[0]
      ? fields[0].path.slice(1).join(' · ') + ' — ' + fields[0].message
      : result?.error?.message ?? 'The request failed.')
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

export function precision(currency: string) {
  try {
    return new Intl.NumberFormat('en-AU', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits ?? 2
  } catch {
    return 2
  }
}

export function money(amount: number | null | undefined, currency: string) {
  return amount == null ? '—' : new Intl.NumberFormat('en-AU', {
    style: 'currency', currency, currencyDisplay: 'code',
  }).format(amount / 10 ** precision(currency))
}

export function localDate(value: string | null | undefined, zone = 'Australia/Adelaide', includeTime = true) {
  if (!value) return '—'
  return new Intl.DateTimeFormat('en-AU', { dateStyle: 'medium', ...(includeTime && { timeStyle: 'short' }),
    timeZone: includeTime ? zone : 'UTC' }).format(new Date(value))
}

export function statusLabel(value: string | null | undefined) {
  return (value ?? 'Awaiting search').toLowerCase().replaceAll('_', ' ').replace(/^./, letter => letter.toUpperCase())
}

export function providerName(name: string) {
  return name === 'google_flights_serpapi' ? 'Google Flights via SerpApi' : name
}
