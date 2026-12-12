import { FormEvent, ReactNode, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { precision, request, Session, Trip, Watch, WatchInput } from './api'

function Field({ name, label, children, ...props }: {
  name: string; label: string; children?: ReactNode;
} & React.InputHTMLAttributes<HTMLInputElement>) {
  return <label className="field"><span>{label}</span>{children ?? <input name={name} {...props} />}</label>
}

const codes = [
  ['include_airlines', 'Include marketing carriers'], ['exclude_airlines', 'Exclude marketing carriers'],
  ['include_operating', 'Include operating carriers'], ['exclude_operating', 'Exclude operating carriers'],
  ['include_transit', 'Include transit airports'], ['exclude_transit', 'Exclude transit airports'],
] as const

const ternary = [
  ['refundable', 'Refundable'], ['changeable', 'Changeable'], ['self_transfer', 'Self-transfer'],
] as const

export default function WatchForm({ existing, session }: { existing?: Watch; session: Session }) {
  const state = useLocation().state as { draft?: Trip; digest?: boolean } | null
  const trip = existing?.request.request ?? state?.draft
  const filters = existing?.filters
  const rules = existing?.rules
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const navigate = useNavigate()

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const str = (key: string) => String(values.get(key) ?? '').trim()
    const optional = (key: string) => str(key) || null
    const number = (key: string) => Number(str(key))
    const optionalNumber = (key: string) => str(key) ? number(key) : null
    const checked = (key: string) => values.has(key)
    const ratio = 10 ** precision(str('currency').toUpperCase())
    const minor = (key: string) => str(key) ? Math.round(number(key) * ratio) : null
    const tripData: WatchInput = {
      request: {
        origin: str('origin'), destination: str('destination'), departure: str('departure'),
        return_date: optional('return_date'), adults: number('adults'), children: number('children'),
        infants: number('infants'), cabin: str('cabin'), market: str('market'), currency: str('currency'),
      },
      flex_departure: number('flex_departure'), flex_return: number('flex_return'),
      paused: existing?.paused ?? false,
      filters: {
        ...Object.fromEntries(codes.map(([key]) => [key, str(key).split(/[\s,]+/).filter(Boolean)])),
        ...Object.fromEntries(ternary.map(([key]) => [key, optional(key) == null ? null : str(key) === 'yes'])),
        maximum_stops: optionalNumber('maximum_stops'), maximum_minutes: optionalNumber('maximum_minutes'),
        checked_bags: optionalNumber('checked_bags'), allow_unknown: checked('allow_unknown'),
        departure_from: optional('departure_from'), departure_through: optional('departure_through'),
        seller: optional('seller'),
      },
      rules: {
        target: minor('target'), absolute_change: minor('absolute_change'),
        percent_change: optionalNumber('percent_change'), cooldown_hours: number('cooldown_hours'),
        hysteresis_percent: number('hysteresis_percent'), initial_target: checked('initial_target'),
        historical_low: checked('historical_low'), increases: checked('increases'), digest: checked('digest'),
        quiet_start: optional('quiet_start'), quiet_end: optional('quiet_end'),
      },
    }
    setBusy(true)
    setError('')
    try {
      const saved = existing
        ? await request<Watch>('/watches/' + existing.id, 'PATCH', { revision: existing.revision, watch: tripData })
        : await request<Watch>('/watches', 'POST', tripData)
      navigate('/watches/' + saved.id)
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const currency = trip?.currency ?? session.currency
  const major = (value: number | null | undefined) => value == null ? '' : value / 10 ** precision(currency)
  return <>
    <Link className="back" to={existing ? '/watches/' + existing.id : '/'}>← {existing ? 'Watch details' : 'All watches'}</Link>
    <h1>{existing ? 'Edit watch' : 'New watch'}</h1>
    <form className="watch-form" onSubmit={save}>
      <section className="panel">
        <h2>Trip details</h2>
        <div className="fields">
          <Field name="origin" label="Origin airport" defaultValue={trip?.origin} required placeholder="ADL" minLength={3} maxLength={3} />
          <Field name="destination" label="Destination airport" defaultValue={trip?.destination} required placeholder="SIN" minLength={3} maxLength={3} />
          <Field name="departure" label="Departure" type="date" required defaultValue={trip?.departure} />
          <Field name="return_date" label="Return (optional)" type="date" defaultValue={trip?.return_date ?? ''} />
          <Field name="flex_departure" label="Flexible departure ± days" type="number" min={0} max={3} defaultValue={existing?.request.flex_departure ?? 0} />
          <Field name="flex_return" label="Flexible return ± days" type="number" min={0} max={3} defaultValue={existing?.request.flex_return ?? 0} />
          <Field name="adults" label="Adults" type="number" min={1} max={9} defaultValue={trip?.adults ?? 1} />
          <Field name="children" label="Children" type="number" min={0} max={8} defaultValue={trip?.children ?? 0} />
          <Field name="infants" label="Infants" type="number" min={0} max={9} defaultValue={trip?.infants ?? 0} />
          <Field name="cabin" label="Cabin"><select name="cabin" defaultValue={trip?.cabin ?? 'economy'}>
            <option value="economy">Economy</option><option value="premium_economy">Premium economy</option>
            <option value="business">Business</option><option value="first">First</option>
          </select></Field>
          <Field name="market" label="Point of sale" defaultValue={trip?.market ?? 'AU'} minLength={2} maxLength={2} required />
          <Field name="currency" label="Currency" defaultValue={currency} minLength={3} maxLength={3} required />
        </div>
      </section>
      <section className="panel">
        <h2>Fare filters</h2>
        <div className="fields">
          {codes.map(([key, label]) => <Field key={key} name={key} label={label} placeholder="Comma-separated codes" defaultValue={filters?.[key]?.join(', ')} />)}
          <Field name="maximum_stops" label="Maximum stops each way" type="number" min={0} max={6} defaultValue={filters?.maximum_stops ?? ''} />
          <Field name="maximum_minutes" label="Maximum minutes each way" type="number" min={1} max={10000} defaultValue={filters?.maximum_minutes ?? ''} />
          <Field name="checked_bags" label="Minimum checked bags" type="number" min={0} max={10} defaultValue={filters?.checked_bags ?? ''} />
          <Field name="departure_from" label="Earliest local departure" type="time" defaultValue={filters?.departure_from ?? ''} />
          <Field name="departure_through" label="Latest local departure" type="time" defaultValue={filters?.departure_through ?? ''} />
          <Field name="seller" label="Seller" defaultValue={filters?.seller ?? ''} />
          {ternary.map(([key, label]) => <Field key={key} name={key} label={label}>
            <select name={key} defaultValue={filters?.[key] == null ? '' : filters[key] ? 'yes' : 'no'}>
              <option value="">Any</option><option value="yes">Yes</option><option value="no">No</option>
            </select>
          </Field>)}
        </div>
        <label className="check"><input name="allow_unknown" type="checkbox" defaultChecked={filters?.allow_unknown} /> Include offers with unknown filtered attributes</label>
      </section>
      <section className="panel">
        <h2>Alert rules</h2>
        <div className="fields">
          <Field name="target" label="Target total in selected currency" type="number" min={0} step="any" defaultValue={major(rules?.target)} />
          <Field name="absolute_change" label="Minimum absolute change" type="number" min={0} step="any" defaultValue={major(rules?.absolute_change)} />
          <Field name="percent_change" label="Minimum percentage change" type="number" min={0} max={100} step="any" defaultValue={rules?.percent_change ?? ''} />
          <Field name="cooldown_hours" label="Cooldown in hours" type="number" min={0} max={168} defaultValue={rules?.cooldown_hours ?? 12} />
          <Field name="hysteresis_percent" label="Rearm above target by (%)" type="number" min={0} max={100} step="any" defaultValue={rules?.hysteresis_percent ?? 2} />
          <Field name="quiet_start" label="Quiet hours start" type="time" defaultValue={rules?.quiet_start ?? ''} />
          <Field name="quiet_end" label="Quiet hours end" type="time" defaultValue={rules?.quiet_end ?? ''} />
        </div>
        <div className="checks">
          <label className="check"><input name="initial_target" type="checkbox" defaultChecked={rules?.initial_target ?? true} /> Alert on the first fare at or below target</label>
          <label className="check"><input name="historical_low" type="checkbox" defaultChecked={rules?.historical_low} /> New historical lows</label>
          <label className="check"><input name="increases" type="checkbox" defaultChecked={rules?.increases} /> Comparable price increases</label>
          <label className="check"><input name="digest" type="checkbox" defaultChecked={rules?.digest ?? state?.digest} /> Daily price emails</label>
        </div>
      </section>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save watch'}</button>
    </form>
  </>
}
