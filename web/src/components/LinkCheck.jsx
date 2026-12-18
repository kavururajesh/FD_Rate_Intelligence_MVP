/* Check connection: can this computer open every bank page? (optional add-on). */
import { useState } from 'react'
import { api } from '../api.js'
import Icon from './Icon.jsx'
import { DataTable, Drawer, Pill, Skeleton } from './ui.jsx'

/* Remove this add-on: delete this file, its one use in pages/Overview.jsx and src/api/links_api.py (or set LINK_CHECK=false in .env). */

const host = (u) => { try { return new URL(u).host.replace(/^www\./, '') } catch { return u } }

function Summary({ r }) {
  const bad = r.total - r.ok
  return (
    <div className="link-sum">
      <div className={`link-big ${bad === 0 ? 'all' : ''}`}><b>{r.ok}</b> of {r.total} pages reachable</div>
      <div className="link-pills">
        <Pill kind="ok" icon="check">{r.ok} OK</Pill>
        {bad > 0 && <Pill kind="bad" icon="alert">{bad} blocked</Pill>}
      </div>
      <div className="hint">Checked {new Date(r.checked_at).toLocaleString()} · took {r.seconds} s · security checks on</div>
    </div>
  )
}

export function LinkCheckButton() {
  const [open, setOpen] = useState(false)
  const [res, setRes] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const run = () => { setBusy(true); setErr(null); api.linkCheck().then(setRes, setErr).finally(() => setBusy(false)) }
  const start = () => { setOpen(true); if (!res && !busy) run() }
  const cols = [
    { key: 'ok', label: 'Status', render: (v) => <Pill kind={v ? 'ok' : 'bad'} icon={v ? 'check' : 'alert'}>{v ? 'OK' : 'Blocked'}</Pill> },
    { key: 'bank', label: 'Bank', render: (v, r) => <span><b>{v}</b> {r.product}</span> },
    { key: 'url', label: 'Page', render: (v) => <a href={v} target="_blank" rel="noopener noreferrer" title={v} className="link-url">{host(v)}<Icon name="arrow" size={12} /></a> },
    { key: 'message', label: 'Result', render: (v, r) => <span style={{ wordBreak: 'break-word' }}>{r.ok ? 'Reachable' : v}</span> },
    { key: 'code', label: 'Code', num: true, render: (v) => (v ? v : '–') },
  ]
  return (
    <>
      <button className="btn sm" onClick={start} title="Check that this computer can open every bank page used for rates"><Icon name="shield" size={15} />Check connection</button>
      {open && (
        <Drawer title="Check connection" subtitle="Can this computer open every bank page used for rates right now?" onClose={() => setOpen(false)}>
          {busy && !res && <><div className="hint" style={{ marginBottom: 10 }}>Checking every bank page - this takes about 20 seconds…</div><Skeleton h={300} /></>}
          {err && <div className="pill bad" style={{ marginBottom: 12 }}>{err.message}</div>}
          {res && (
            <div style={{ opacity: busy ? 0.55 : 1 }}>
              <Summary r={res} />
              <DataTable cols={cols} rows={res.rows} />
              <p className="hint" style={{ marginTop: 12 }}>
                Use the <b>office network</b>. Some banks (for example HDFC) refuse connections from a VPN outside India, so they show as <b>Blocked</b> on a VPN.
              </p>
            </div>)}
          <div className="row" style={{ marginTop: 14, justifyContent: 'flex-end' }}>
            <button className="btn primary" onClick={run} disabled={busy}><Icon name="refresh" size={15} />{busy ? 'Checking…' : 'Check again'}</button>
          </div>
        </Drawer>)}
    </>
  )
}
