import { useState } from 'react'

export default function AirlineLogo({ code }: { code: string }) {
  const [failed, setFailed] = useState(false)
  return failed || code === 'ZZ' || !/^[A-Z0-9]{2}$/.test(code)
    ? <span className="airline-mark" aria-hidden="true">{code}</span>
    : <img className="airline-mark" alt="" width="26" height="26" loading="lazy" referrerPolicy="no-referrer"
      src={`https://www.gstatic.com/flights/airline_logos/70px/${code}.png`} onError={() => setFailed(true)} />
}
