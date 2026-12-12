import { FormEvent, lazy, ReactNode, Suspense, useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, NavLink, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { ApiError, History, Job, Notification, OfferResponse, Operations, Session, Watch, localDate, money,
  providerName, request, statusLabel, useCredentials } from './api'
import MatchingOffers from './MatchingOffers'
import ResendSettings, { ResendStatus } from './ResendSettings'
import { airlineSeries, carrierNames } from './flightTable'
import WatchForm from './WatchForm'
import WatchWidget from './WatchWidget'
import './style.css'

const HistoryChart = lazy(() => import('./HistoryChart'))

function useLoad<T>(path: string, revision = 0) {
  const [state, setState] = useState<{ data?: T; error?: string }>({})
  useEffect(() => {
    let current = true
    request<T>(path).then(data => { if (current) setState({ data }) })
      .catch(error => { if (current) setState({ error: (error as Error).message }) })
    return () => { current = false }
  }, [path, revision])
  return state
}

function Load<T>({ result, children }: { result: { data?: T; error?: string }; children: (data: T) => ReactNode }) {
  if (result.error) return <p className="error" role="alert">{result.error}</p>
  if (result.data === undefined) return <p role="status" className="muted">Loading…</p>
  return <>{children(result.data)}</>
}

function Brand() {
  return <Link to="/" className="brand"><span className="radar" aria-hidden="true"><i /></span>FareRadar</Link>
}

function Login({ onLogin }: { onLogin: (session: Session) => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      onLogin(await request<Session>('/session', 'POST', Object.fromEntries(fields)))
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }
  return <div className="login"><div className="login-inner"><Brand />
    <form className="panel" onSubmit={submit}>
      <h1>Sign in</h1>
      <label className="field"><span>Email</span><input name="email" type="email" autoComplete="username" required /></label>
      <label className="field"><span>Password</span><input name="password" type="password" autoComplete="current-password" required /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
    </form>
  </div></div>
}

function WatchList({ session }: { session: Session }) {
  const [page, setPage] = useState(0)
  const result = useLoad<Watch[]>('/watches?limit=20&offset=' + page * 20)
  return <><WatchWidget session={session} />
    <h2 className="watch-list-title">Flight watches</h2>
    <Load result={result}>{watches => watches.length === 0 ? <section className="panel watch-list-empty">
      <p className="muted">{page === 0 ? 'No watches yet.' : 'No more watches.'}</p>
    </section> : <div className="watch-grid">{watches.map(watch => {
      const trip = watch.request.request
      return <Link className="panel watch-card" key={watch.id} to={'/watches/' + watch.id}>
        <div className="card-top"><span className="label">{trip.return_date ? 'Return' : 'One way'} · {statusLabel(trip.cabin)}</span>
          <span className={watch.paused ? 'pill' : 'pill green'}>{watch.paused ? 'Paused' : 'Active'}</span></div>
        <h2>{trip.origin} <span className="route-arrow">→</span> {trip.destination}</h2>
        <p className="muted">{localDate(trip.departure, session.timezone, false)}
          {trip.return_date && ' – ' + localDate(trip.return_date, session.timezone, false)}</p>
        <div className="card-bottom"><div><span className="label">Last recorded fare</span>
          <strong>{money(watch.last_price, trip.currency)}</strong></div><span aria-hidden="true" className="route-arrow">↗</span></div>
      </Link>
    })}</div>}</Load>
    {(page > 0 || result.data?.length === 20) && <div className="actions pager">
      <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
      <button className="secondary" disabled={result.data?.length !== 20} onClick={() => setPage(page + 1)}>Next</button>
    </div>}
  </>
}

function WatchPage({ session, edit = false }: { session: Session; edit?: boolean }) {
  const { id } = useParams()
  const result = useLoad<Watch>('/watches/' + id)
  return <Load result={result}>{watch => edit
    ? <WatchForm key={watch.id} existing={watch} session={session} />
    : <WatchDetail key={watch.id + ":" + watch.revision} initial={watch} session={session} />}</Load>
}

function WatchDetail({ initial, session }: { initial: Watch; session: Session }) {
  const [watch, setWatch] = useState(initial)
  const [refresh, setRefresh] = useState(0)
  const [jobIds, setJobIds] = useState<number[]>([])
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const navigate = useNavigate()
  const path = '/watches/' + watch.id
  const offers = useLoad<OfferResponse>(path + '/offers?flight_table=true', refresh)
  const history = useLoad<History[]>(path + '/history', refresh)
  const [horizon, setHorizon] = useState(7)
  const forecast = useLoad<{ status: string; reason?: string; currency?: string; p10?: number; p50?: number;
    p90?: number; probability_lower?: number; samples?: number }>(path + '/forecast?horizon=' + horizon, refresh)
  const trip = watch.request.request
  const currency = trip.currency
  const zone = session.timezone
  const pending = jobIds.length > 0
  const suggestedJobs = offers.data?.coverage.map(row => row.active_job).filter((id): id is number => id != null).join(',') ?? ''
  useEffect(() => {
    if (!suggestedJobs || pending || refresh > 0) return
    setJobIds([...new Set(suggestedJobs.split(',').map(Number))])
  }, [suggestedJobs, pending, refresh])

  useEffect(() => {
    if (!jobIds.length) return
    let active = true
    let delay = 700
    let timer: ReturnType<typeof setTimeout>
    let count = 0
    async function check() {
      try {
        const jobs = await Promise.all(jobIds.map(id => request<Job>('/jobs/' + id)))
        if (!active) return
        if (jobs.every(job => !['todo', 'doing'].includes(job.status))) {
          setNote(jobs.some(job => job.status === 'failed') ? 'A search failed. See collection status below.' : 'Search jobs finished.')
          setRefresh(value => value + 1)
          setJobIds([])
          return
        }
        if (++count >= 12) {
          setNote('Search is still queued. Check Operations for its status.')
          setRefresh(value => value + 1)
          setJobIds([])
          return
        }
        delay = Math.min(delay * 1.6, 12000)
        timer = setTimeout(check, delay)
      } catch (failure) {
        if (active) { setError((failure as Error).message); setJobIds([]); setRefresh(value => value + 1) }
      }
    }
    timer = setTimeout(check, delay)
    return () => { active = false; clearTimeout(timer) }
  }, [jobIds])

  async function action(kind: 'pause' | 'refresh' | 'delete') {
    setBusy(true)
    setError('')
    setNote('')
    try {
      if (kind === 'pause') {
        setWatch(await request<Watch>(path, 'PATCH', { revision: watch.revision,
          watch: { ...watch.request, filters: watch.filters, rules: watch.rules, paused: !watch.paused } }))
        setRefresh(value => value + 1)
      } else if (kind === 'refresh') {
        const result = await request<{ job_ids: number[] }>(path + '/refresh', 'POST')
        setJobIds(result.job_ids)
        setNote('Search queued.')
      } else {
        await request(path, 'DELETE')
        navigate('/')
      }
    } catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }

  const names = useMemo(() => offers.data ? carrierNames(offers.data) : new Map<string, string>(), [offers.data])
  const series = useMemo(() => offers.data ? airlineSeries(offers.data.flight_table, names) : [], [offers.data, names])
  const current = offers.data?.offers.find(offer => !offer.stale && !offer.indicative)
  const known = offers.data?.offers[0]
  return <>
    <Link to="/" className="back">← All watches</Link>
    <div className="page-heading"><div><h1>{trip.origin} <span className="route-arrow">→</span> {trip.destination}</h1>
      <p className="muted">{localDate(trip.departure, zone, false)}{trip.return_date && ' – ' + localDate(trip.return_date, zone, false)}
        {' · ' + statusLabel(trip.cabin) + ' · ' + (trip.adults + trip.children + trip.infants)} travellers</p></div>
      <div className="actions"><Link className="secondary" to={path + '/edit'}>Edit watch</Link>
        <button className="primary" disabled={busy || pending || watch.paused} onClick={() => action('refresh')}>Refresh fares</button></div>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {note && <p className="muted" role="status">{note}</p>}
    <div className="metrics">
      <section className="panel"><span className="label">{current ? 'Latest matching quote' : 'Last known matching quote'}</span><strong>{money((current ?? known)?.price, currency)}</strong>
        <span className="muted">{(current ?? known) ? localDate((current ?? known)?.fetched_at, zone) : 'Awaiting qualifying fares'}</span></section>
      <section className="panel"><span className="label">Historical low</span>
        <strong>{money(offers.data?.baseline?.historic_low, currency)}</strong><span className="muted">Comparable fares for this revision</span></section>
      <section className="panel"><span className="label">Coverage</span><strong>{offers.data?.complete ? 'Complete' : offers.data?.coverage.length ? 'Partial' : 'Pending'}</strong>
        <span className="muted">{offers.data?.unsearched ? offers.data.unsearched + ' date combinations unchecked' : 'Eligible source and date combinations'}</span></section>
    </div>
    <section className="panel section"><h2>Price history</h2>
      <Load result={offers}>{() => <Suspense fallback={<p className="muted">Loading chart…</p>}>
        <HistoryChart series={series} currency={currency} />
      </Suspense>}</Load>
      <Load result={history}>{points => points.length > 0 && <details><summary>View price history as a table</summary>
        <div className="table-wrap"><table><thead><tr><th>Checked</th><th>Provider</th><th>Lowest matching fare</th><th>Result</th></tr></thead>
          <tbody>{points.slice().reverse().map(point => <tr key={point.id}>
            <td>{localDate(point.fetched_at, zone)}</td><td>{providerName(point.provider)}</td>
            <td>{money(point.price, currency)}</td><td>{statusLabel(point.status)}{point.indicative ? ' · Indicative' : ''}</td>
          </tr>)}</tbody></table></div>
      </details>}</Load>
    </section>
    <section className="panel section"><h2>Matching offers</h2>
      {offers.data?.baseline?.pending_drop_price && <p role="status">A large price drop is awaiting confirmation.</p>}
      <Load result={offers}>{data => <MatchingOffers data={data} names={names} zone={zone} />}</Load>
    </section>
    <section className="panel section"><h2>Collection status</h2><Load result={offers}>{data => data.coverage.length
      ? <div className="table-wrap"><table><thead><tr><th>Provider</th><th>Result</th><th>Last success</th><th>Next check</th><th>Interval</th></tr></thead>
        <tbody>{data.coverage.map(row => <tr key={row.provider + row.target_id}><td>{providerName(row.provider)}</td>
          <td>{statusLabel(row.status)}{row.stale && row.success_at && ' · Stale'}{row.warning && <div className="muted">{row.warning}</div>}
            {row.price_insights?.typical_price_range && <div className="muted">Provider’s typical range {row.price_insights.typical_price_range.map(price => money(price, row.price_insights!.currency)).join(' – ')}</div>}
          </td><td>{localDate(row.upstream_fetched_at ?? row.success_at, zone)}</td>
          <td>{watch.paused ? 'Paused' : localDate(row.due_at, zone)}</td><td>{row.interval_hours ? row.interval_hours + ' hours' : '—'}</td></tr>)}</tbody></table></div>
      : <p className="muted">No eligible source is configured for this watch.</p>}</Load></section>
    <section className="panel section"><h2>Forecast</h2>
      {session.mode === 'real' && <label className="field"><span>Forecast horizon</span>
        <select value={horizon} onChange={event => setHorizon(Number(event.target.value))}>
          <option value={7}>7 days</option><option value={14}>14 days</option><option value={30}>30 days</option>
        </select></label>}
      <Load result={forecast}>{data => data.status === 'available' ? <>
        <p>Estimated range {money(data.p10, data.currency ?? currency)} to {money(data.p90, data.currency ?? currency)}</p>
        <p className="muted">Median {money(data.p50, data.currency ?? currency)} · {Math.round((data.probability_lower ?? 0) * 100)}% estimate of a lower fare · {data.samples} comparable samples</p>
      </> : <p className="muted">{statusLabel(data.status)} · {data.reason}</p>}</Load>
    </section>
    <div className="actions section"><button className="secondary" disabled={busy} onClick={() => action('pause')}>{watch.paused ? 'Resume watch' : 'Pause watch'}</button>
      {confirmDelete ? <><button className="danger" disabled={busy} onClick={() => action('delete')}>Confirm delete</button>
        <button className="secondary" onClick={() => setConfirmDelete(false)}>Keep watch</button></>
        : <button className="quiet danger-text" onClick={() => setConfirmDelete(true)}>Delete watch</button>}</div>
  </>
}

function Notifications({ session }: { session: Session }) {
  const [page, setPage] = useState(0)
  const result = useLoad<Notification[]>('/notifications?limit=25&offset=' + page * 25)
  const email = useLoad<ResendStatus>('/notifications/resend')
  return <><h1>Notifications</h1>
    <section className="panel section"><h2>Email delivery</h2>
      <Load result={email}>{initial => <ResendSettings initial={initial} />}</Load>
      <p className="muted email-settings-hint">Enable Daily price emails when creating or editing a watch. A watch sends one update on days when a fresh matching fare is collected.</p>
    </section>
    <section className="panel section"><h2>Delivery history</h2><Load result={result}>{rows => rows.length ?
    <div className="table-wrap"><table><thead><tr><th>Watch</th><th>Alert</th><th>Fare</th><th>Created</th><th>Delivery</th></tr></thead><tbody>
      {rows.map(row => <tr key={row.id}><td><Link to={'/watches/' + row.watch_id}>Watch {row.watch_id}</Link></td>
        <td>{row.reasons.join(', ')}</td><td>{money(row.current, row.currency)}</td><td>{localDate(row.created_at, session.timezone)}</td>
        <td>{statusLabel(row.status)}{row.status === 'accepted' && ' by relay'}{row.error && ' · ' + row.error}</td></tr>)}
    </tbody></table></div> : <p className="muted">No notifications on this page.</p>}</Load></section>
    {(page > 0 || result.data?.length === 25) && <div className="actions pager">
      <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
      <button className="secondary" disabled={result.data?.length !== 25} onClick={() => setPage(page + 1)}>Next</button>
    </div>}
  </>
}

function OperationsPage({ session }: { session: Session }) {
  const [version, setVersion] = useState(0)
  const [page, setPage] = useState(0)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const providers = useLoad<Operations>('/admin/providers', version)
  const jobs = useLoad<Job[]>('/admin/jobs?limit=25&offset=' + page * 25, version)
  async function act(path: string, method = 'POST', body?: unknown, success = '') {
    setError('')
    setNote('')
    setBusy(true)
    try { await request(path, method, body); setVersion(value => value + 1); setNote(success) }
    catch (failure) { setError((failure as Error).message) }
    finally { setBusy(false) }
  }
  return <><div className="page-heading"><h1>Operations</h1><button className="secondary" onClick={() => setVersion(version + 1)}>Refresh status</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {note && <p role="status" className="muted">{note}</p>}
    <Load result={providers}>{data => <>
      <div className="metrics"><section className="panel"><span className="label">Searches today</span><strong>{data.total_today} / {data.daily_budget}</strong></section>
        <section className="panel"><span className="label">Database usage</span><strong>{(data.disk.bytes / 1048576).toFixed(1)} MiB</strong>
          <span className="muted">{data.disk.paused ? 'Ingestion paused' : data.disk.warning ? 'Approaching storage limit' : 'Within storage budget'}</span></section></div>
      <section className="panel section"><h2>Providers</h2><div className="table-wrap"><table><thead><tr><th>Provider</th><th>Status</th><th>Fetch interval</th><th>Searches today</th><th>Last success</th><th>Last error</th><th>Action</th></tr></thead>
        <tbody>{data.providers.map(provider => <tr key={provider.name}><td>{providerName(provider.name)}</td><td>{provider.paused ? 'Paused' :
          provider.circuit_until && new Date(provider.circuit_until).getTime() > Date.now() ? 'Cooling down' :
          provider.available ? provider.demo ? 'Synthetic' : 'Available' : 'Unavailable'}</td>
          <td><form className="provider-interval" key={provider.fetch_interval_hours ?? 'auto'} onSubmit={event => {
            event.preventDefault()
            const value = new FormData(event.currentTarget).get('hours')
            void act('/admin/providers/' + encodeURIComponent(provider.name) + '/fetch-interval', 'PUT',
              { fetch_interval_hours: value ? Number(value) : null },
              `Fetch interval saved for ${providerName(provider.name)}.`)
          }}>
            <label className="field"><span className="sr-only">Fetch interval in hours for {providerName(provider.name)}</span>
              <input name="hours" type="number" min={provider.minimum_fetch_interval_hours} max={168} step={1}
                placeholder="Auto" defaultValue={provider.fetch_interval_hours ?? ''} disabled={busy} /></label>
            <button className="secondary" aria-label={`Save fetch interval for ${providerName(provider.name)}`} disabled={busy}>Save</button>
          </form>
            <span className="muted provider-interval-hint">Hours · Blank uses Auto
              {provider.minimum_return_fetch_interval_hours > provider.minimum_fetch_interval_hours &&
                ` · Min ${provider.minimum_fetch_interval_hours}h one-way, ${provider.minimum_return_fetch_interval_hours}h return`}</span>
          </td>
          <td>{provider.searches_today} / {provider.daily_budget}
            {provider.quota && <div className="muted">{provider.quota.remaining} credits left · renews {localDate(provider.quota.renewal_day, session.timezone, false)}</div>}
          </td><td>{localDate(provider.last_success, session.timezone)}</td>
          <td>{provider.last_error ? statusLabel(provider.last_error) : '—'}</td><td>{provider.available && <button className="secondary" disabled={busy}
            onClick={() => act('/admin/providers/' + provider.name + '/' + (provider.paused ? 'resume' : 'pause'))}>{provider.paused ? 'Resume' : 'Pause'}</button>}</td></tr>)}</tbody>
      </table></div></section>
    </>}</Load>
    <section className="panel section"><h2>Recent jobs</h2><Load result={jobs}>{rows => rows.length ? <div className="table-wrap">
      <table><thead><tr><th>Job</th><th>Queue</th><th>Status</th><th>Result</th><th>Attempts</th><th>Action</th></tr></thead><tbody>
        {rows.map(row => <tr key={row.id}><td>{row.id}</td><td>{statusLabel(row.queue_name)}</td><td>{statusLabel(row.status)}</td>
          <td>{row.search_status ? statusLabel(row.search_status) : '—'}{row.warning && ' · ' + row.warning}</td><td>{row.attempts}</td>
          <td>{row.status === 'failed' && row.queue_name === 'collection' && <button className="secondary" disabled={busy}
            onClick={() => act('/admin/jobs/' + row.id + '/replay')}>Replay</button>}</td></tr>)}
      </tbody></table></div> : <p className="muted">No jobs on this page.</p>}</Load></section>
    {(page > 0 || jobs.data?.length === 25) && <div className="actions pager">
      <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
      <button className="secondary" disabled={jobs.data?.length !== 25} onClick={() => setPage(page + 1)}>Next</button>
    </div>}
  </>
}

function App() {
  const [session, setSession] = useState<Session | null>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  function authenticated(data: Session | null) {
    useCredentials(data)
    setSession(data)
  }
  useEffect(() => {
    let active = true
    request<Session>('/session').then(data => { if (active) authenticated(data) }).catch(failure => {
      if (!active) return
      if (failure instanceof ApiError && failure.status === 401) authenticated(null)
      else setError((failure as Error).message)
    })
    return () => { active = false }
  }, [attempt])
  if (session === undefined) return <main className="shell">{error ? <><p className="error" role="alert">{error}</p>
    <button className="secondary" onClick={() => { setError(''); setAttempt(attempt + 1) }}>Retry</button></> : <p role="status">Loading…</p>}</main>
  if (!session) return <Login onLogin={authenticated} />
  return <><header className="site-header"><div className="shell header-inner"><Brand />
    <nav aria-label="Main navigation"><NavLink to="/" end>Watches</NavLink><NavLink to="/notifications">Notifications</NavLink><NavLink to="/operations">Operations</NavLink></nav>
    <button className="signout" onClick={async () => {
      try { await request('/session', 'DELETE'); authenticated(null) }
      catch (failure) { setError((failure as Error).message) }
    }}>Sign out</button></div></header>
    <main className="shell content">
      {session.mode === 'demo' && <div className="demo-banner"><span aria-hidden="true" />Demo mode · Fares are synthetic</div>}
      {error && <p className="error" role="alert">{error}</p>}
      <Routes><Route path="/" element={<WatchList session={session} />} />
        <Route path="/watches/new" element={<WatchForm session={session} />} />
        <Route path="/watches/:id" element={<WatchPage key="details" session={session} />} />
        <Route path="/watches/:id/edit" element={<WatchPage key="edit" session={session} edit />} />
        <Route path="/notifications" element={<Notifications session={session} />} />
        <Route path="/operations" element={<OperationsPage session={session} />} />
        <Route path="*" element={<><h1>Page not found</h1><Link to="/">Back to watches</Link></>} />
      </Routes>
    </main>
  </>
}

createRoot(document.getElementById('root')!).render(<BrowserRouter><App /></BrowserRouter>)
