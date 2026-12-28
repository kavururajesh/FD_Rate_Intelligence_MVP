/* What did not work in the newest refresh (a bank that could not be read, a stopped refresh, no refresh today). */
import Icon from './Icon.jsx'

const when = (iso) => (iso ? new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '')

/** Warning box listing every problem of the newest refresh; nothing when all went well. */
export function RefreshNotice({ r }) {
  if (!r?.problems?.length) return null
  return (
    <div className="data-notice warn" role="alert"><Icon name="alert" size={16} />
      <span><b>Something did not work{r.at ? ` in the refresh of ${when(r.at)}` : ''}.</b>
        <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{r.problems.map((p, i) => <li key={i}>{p}</li>)}</ul></span></div>)
}

/** Card at the bottom of Overview: the problems of the newest refresh, or that every bank page was read. */
export function RefreshCard({ r }) {
  if (!r) return null
  return (
    <div className="card card-pad">
      <h3 className="card-title"><Icon name="refresh" size={18} />Last refresh{r.at ? ` · ${when(r.at)}` : ''}</h3>
      {r.problems?.length ? <RefreshNotice r={r} />
        : <p className="hint" style={{ margin: 0 }}><Icon name="check" size={15} /> Every bank page was read in the last refresh.</p>}
    </div>)
}
