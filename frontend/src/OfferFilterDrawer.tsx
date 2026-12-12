import { useId, useRef, useState } from 'react'
import AirlineLogo from './AirlineLogo'
import { FlightFilters, carrierLabel, emptyFlightFilters } from './flightTable'

export function transferLabel(stops: number) {
  return stops === 0 ? 'Direct' : stops === 1 ? '1 transfer' : `${stops === 3 ? '3+' : stops} transfers`
}

function toggle<T>(values: T[], value: T, checked: boolean) {
  return checked ? [...values, value] : values.filter(item => item !== value)
}

export default function OfferFilterDrawer({ carriers, names, filters, onApply }: {
  carriers: string[]; names: Map<string, string>; filters: FlightFilters; onApply: (value: FlightFilters) => void;
}) {
  const drawer = useRef<HTMLDialogElement>(null)
  const title = useId()
  const [draft, setDraft] = useState(filters)
  const close = () => drawer.current?.close()

  return <>
    <button className="secondary" type="button" aria-haspopup="dialog" onClick={() => {
      setDraft(filters)
      drawer.current?.showModal()
    }}>Filters</button>
    <dialog ref={drawer} className="offer-filter-drawer" aria-labelledby={title}
      onClick={event => { if (event.target === event.currentTarget) close() }}>
      <form onSubmit={event => { event.preventDefault(); onApply(draft); close() }}>
        <header>
          <h2 id={title}>Filter flights</h2>
          <button type="button" className="quiet" aria-label="Close filters" onClick={close}>×</button>
        </header>
        <div className="offer-filter-fields">
          <fieldset><legend>Outbound departure dates</legend><div className="offer-date-fields">
            <label className="field"><span>From</span><input type="date" value={draft.from}
              onChange={event => setDraft({ ...draft, from: event.target.value })} /></label>
            <label className="field"><span>Through</span><input type="date" min={draft.from || undefined} value={draft.through}
              onChange={event => setDraft({ ...draft, through: event.target.value })} /></label>
          </div></fieldset>
          <fieldset><legend>Airlines</legend><div className="offer-airline-options">
            {carriers.map(code => <label key={code}><input type="checkbox" checked={draft.airlines.includes(code)}
              onChange={event => setDraft({ ...draft, airlines: toggle(draft.airlines, code, event.target.checked) })} />
              <AirlineLogo code={code} /><span>{carrierLabel(names, code)}</span></label>)}
            {!carriers.length && <span className="muted">Airline unavailable</span>}
          </div></fieldset>
          <fieldset><legend>Transfers per leg</legend><div className="offer-transfer-options">
            {[0, 1, 2, 3].map(count => <label key={count}><input type="checkbox" checked={draft.stops.includes(count)}
              onChange={event => setDraft({ ...draft, stops: toggle(draft.stops, count, event.target.checked) })} />
              {transferLabel(count)}</label>)}
          </div></fieldset>
        </div>
        <footer>
          <button type="button" className="secondary" onClick={() => setDraft(emptyFlightFilters)}>Reset</button>
          <button type="submit" className="primary">Apply filters</button>
        </footer>
      </form>
    </dialog>
  </>
}
