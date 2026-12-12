import { FormEvent, useState } from 'react'
import { request } from './api'

export type ResendStatus = {
  editable: boolean
  source: 'demo' | 'unconfigured' | 'server' | 'web' | 'disabled'
  sender: string | null
}

const endpoint = '/notifications/resend'
const sourceText: Record<ResendStatus['source'], string> = {
  demo: 'Demo uses local email delivery.',
  unconfigured: 'Resend is unconfigured.',
  server: 'Resend uses the server configuration.',
  web: 'Resend is configured in FareRadar.',
  disabled: 'Resend is disabled.',
}

export default function ResendSettings({ initial }: { initial: ResendStatus }) {
  const [status, setStatus] = useState(initial)
  const [sender, setSender] = useState(initial.source === 'web' ? initial.sender ?? '' : '')
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')

  async function change(disable = false) {
    setBusy(true)
    setError('')
    setNote('')
    try {
      const next = disable
        ? await request<ResendStatus>(endpoint, 'DELETE')
        : await request<ResendStatus>(endpoint, 'PUT', { sender, ...(apiKey.trim() && { api_key: apiKey.trim() }) })
      setStatus(next)
      setSender(next.sender ?? '')
      setApiKey('')
      setNote(disable ? 'Resend disabled.' : 'Resend settings saved.')
    } catch (failure) {
      setError((failure as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void change()
  }

  return <div className="email-settings">
    <p className="muted">{sourceText[status.source]} {status.source === 'server' && status.sender}</p>
    {status.editable && <form onSubmit={submit}>
      <p>Use a sender on your verified Resend domain and a sending API key.</p>
      <div className="email-settings-fields">
        <label className="field"><span>Sender email</span><input type="email" required maxLength={254}
          autoComplete="off" value={sender} onChange={event => setSender(event.target.value)} /></label>
        <label className="field"><span>Resend API key</span><input type="password" required={status.source !== 'web'} maxLength={256}
          autoComplete="new-password" spellCheck={false} value={apiKey} onChange={event => setApiKey(event.target.value)}
          placeholder={status.source === 'web' ? 'Leave blank to keep the saved key' : undefined} /></label>
      </div>
      <div className="actions">
        <button className="primary" disabled={busy}>Save Resend settings</button>
        {['web', 'server'].includes(status.source) && <button className="secondary" type="button"
          disabled={busy} onClick={() => void change(true)}>Disable Resend</button>}
      </div>
      {note && <p role="status">{note}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </form>}
  </div>
}
