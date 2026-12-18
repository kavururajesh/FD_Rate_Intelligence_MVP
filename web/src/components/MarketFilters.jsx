/* Filter bar: deposit amount, period, type and banks to compare. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Icon from './Icon.jsx'
import { periodLabel, statusLabel, useStored } from '../util.js'

export const DEFAULT_F = { policy: 'callable', banks: null, statuses: null, amount: 15, tenor: 90, day: null, position: '', severity: '', group: '', date: null }

/** The filters. Everything is remembered between visits EXCEPT the date: the application always opens on today (date = null). */
export function useMarketFilters() {
  const [stored, setStored] = useStored('fd.mkt.v1', DEFAULT_F)
  const [date, setDate] = useState(null)
  const f = useMemo(() => ({ ...stored, date }), [stored, date])
  const setF = useCallback((nf) => { const { date: d = null, ...rest } = nf; setDate(d); setStored(rest) }, [setStored])
  return [f, setF]
}

/** Query-string parameters the market API understands. */
export function marketParams(f, mode) {
  const p = { mode, policy: f.policy }
  if (f.banks) p.banks = f.banks.join(',')
  if (f.statuses) p.statuses = f.statuses.join(',')
  if (mode === 'live' && f.date) p.date = f.date          // a chosen past day; no date = today
  return p
}

/** Global filter bar: bank, amount, tenor, product policy, data status, position, severity, tenor group. `show` picks which controls a page needs. */
export default function MarketFilters({ opts, f, setF, show = ['bank', 'amount', 'tenor', 'policy', 'status', 'position', 'severity', 'group'] }) {
  const [open, setOpen] = useState(false)
  const [shut, setShut] = useState(() => window.innerWidth < 900)
  const pop = useRef(null)
  useEffect(() => { const h = (e) => pop.current && !pop.current.contains(e.target) && setOpen(false); document.addEventListener('mousedown', h); return () => document.removeEventListener('mousedown', h) }, [])
  useEffect(() => {                                                    // dashboards use the fixed buckets: a saved older amount -> its bucket's representative amount
    const bs = opts?.amount_bands
    if (!bs?.length || bs.some((b) => b.value === f.amount)) return
    const k = bs.find((b) => b.lo <= f.amount && (b.hi == null || f.amount < b.hi)) || bs[bs.length - 1]
    setF({ ...f, amount: k.value })
  }, [opts, f.amount])
  if (!opts) return null
  const set = (patch) => setF({ ...f, ...patch })
  const chosen = f.banks ?? opts.peers
  const st = f.statuses ?? opts.default_statuses
  const has = (k) => show.includes(k)
  const near = (list, v, key = (x) => x) => list.reduce((a, b) => (Math.abs(key(b) - v) < Math.abs(key(a) - v) ? b : a))
  // fixed amount buckets, each valued at a representative deposit amount (value); an older saved amount selects the bucket that contains it
  const bands = opts.amount_bands || opts.amounts.map((a) => ({ value: a, lo: a, hi: null, label: `₹${a} Cr` }))
  const band = bands.find((b) => b.value === f.amount) || bands.find((b) => (b.lo ?? b.value) <= f.amount && (b.hi == null || f.amount < b.hi)) || bands[bands.length - 1]
  const snap = opts.snapshot
  const days = snap?.kind === 'live' ? snap.dates || [] : []
  const dayLabel = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
  return (
    <div className={`filters ${shut ? 'collapsed' : ''}`} role="search" aria-label="Filters">
      <button className="btn filters-toggle" onClick={() => setShut(!shut)} aria-expanded={!shut}><span><Icon name="filter" size={16} /> Filters · {band.label} · {periodLabel(f.tenor)}</span><Icon name="down" size={15} /></button>
      {snap?.kind === 'live' && !has('nodate') && <div className="field"><label htmlFor="f-date">Rates as of</label>
        <select id="f-date" value={f.date || ''} onChange={(e) => set({ date: e.target.value || null })} title="Today by default. Pick any day that has a validated daily snapshot to see that day's exact rates, rankings and analytics">
          <option value="">Today{snap.is_today || !snap.data_date ? '' : ` (latest verified: ${dayLabel(snap.data_date)})`}</option>
          {days.filter((d) => d !== snap.today).map((d) => <option key={d} value={d}>{dayLabel(d)}</option>)}</select></div>}
      {has('amount') && <div className="field"><label htmlFor="f-amt">Deposit amount</label>
        <select id="f-amt" value={band.value} onChange={(e) => set({ amount: +e.target.value })} title="Each bank is compared at its exact published rate for a typical deposit in this range (shown in brackets)">{bands.map((b) => <option key={b.value} value={b.value}>{b.label} (compared at ₹{b.value} Cr)</option>)}</select></div>}
      {has('tenor') && <div className="field"><label htmlFor="f-ten">Deposit period</label>
        <select id="f-ten" value={(opts.tenors.find((t) => f.tenor >= t.band_lo && f.tenor <= t.band_hi) || near(opts.tenors, f.tenor, (t) => t.days)).days} onChange={(e) => set({ tenor: +e.target.value, day: null })}>{opts.tenors.map((t) => <option key={t.days} value={t.days}>{t.label}</option>)}</select></div>}
      {has('day') && <div className="field"><label htmlFor="f-day">Exact day (optional)</label>
        <input id="f-day" type="number" min="1" max="3650" placeholder="e.g. 90" value={f.day ?? ''} onChange={(e) => { const v = e.target.value === '' ? null : Math.max(1, Math.min(3650, +e.target.value)); set(v == null ? { day: null } : { day: v, tenor: v }) }} title="Read every bank's rate at exactly this many days instead of the period's compare-at day" /></div>}
      {has('policy') && <div className="field"><label htmlFor="f-pol">Deposit type</label>
        <select id="f-pol" value={f.policy} onChange={(e) => set({ policy: e.target.value })} title="Which deposit product of each bank is compared">
          <option value="callable">Callable (early withdrawal allowed)</option><option value="noncallable">Non-callable (locked in)</option><option value="best">Best rate of each bank</option></select></div>}
      {has('bank') && <div className="field pop-wrap" ref={pop}><span className="lbl">Banks to compare</span>
        <button className="btn" onClick={() => setOpen(!open)} aria-expanded={open}><Icon name="bank" size={16} />{chosen.length === opts.peers.length ? `All banks (${opts.peers.length})` : chosen.length === 0 ? 'No banks selected' : `${chosen.length} of ${opts.peers.length} banks`}<Icon name="down" size={15} /></button>
        {open && <div className="pop"><div className="pop-head"><b>Banks to compare with Sberbank</b><span className="pop-actions"><button className="linkbtn" onClick={() => set({ banks: null })} disabled={chosen.length === opts.peers.length}>Select all</button><button className="linkbtn" onClick={() => set({ banks: [] })} disabled={chosen.length === 0}>Deselect all</button></span></div>
          <div className="pop-list">{opts.peers.map((b) => <label key={b} className="check"><input type="checkbox" checked={chosen.includes(b)} onChange={() => { const next = chosen.includes(b) ? chosen.filter((x) => x !== b) : [...chosen, b]; set({ banks: next.length === opts.peers.length ? null : next }) }} />{b}</label>)}</div></div>}</div>}
      {has('status') && <div className="field"><span className="lbl">Include rates from</span><div className="quick">{opts.statuses.map((s) => (
        <button key={s} className={`chip ${st.includes(s) ? 'on' : ''}`} disabled={s === 'current'} onClick={() => set({ statuses: st.includes(s) ? st.filter((x) => x !== s) : [...st, s] })}>{st.includes(s) && <Icon name="check" size={13} />}{statusLabel(s)}</button>))}</div></div>}
      {has('position') && <div className="field"><label htmlFor="f-pos">Position</label>
        <select id="f-pos" value={f.position} onChange={(e) => set({ position: e.target.value })}><option value="">All</option>{opts.positions.map((p) => <option key={p}>{p}</option>)}</select></div>}
      {has('severity') && <div className="field"><label htmlFor="f-sev">Gap severity</label>
        <select id="f-sev" value={f.severity} onChange={(e) => set({ severity: e.target.value })}><option value="">All</option>{opts.severities.map((p) => <option key={p}>{p}</option>)}</select></div>}
      {has('group') && <div className="field"><label htmlFor="f-grp">Tenor group</label>
        <select id="f-grp" value={f.group} onChange={(e) => set({ group: e.target.value })}><option value="">All</option>{opts.groups.map((p) => <option key={p}>{p}</option>)}</select></div>}
      <div className="field"><span className="lbl">&nbsp;</span><button className="linkbtn" onClick={() => setF(DEFAULT_F)}>Reset filters</button></div>
    </div>
  )
}
