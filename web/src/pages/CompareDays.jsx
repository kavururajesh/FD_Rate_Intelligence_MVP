/* Compare dates: every bank's rate on two stored days for the same deposit, and everything that moved between them. */
import { useEffect, useState } from 'react'
import Icon from '../components/Icon.jsx'
import { DataTable, Kpi, Pill } from '../components/ui.jsx'
import { ChartBox, Shell, bps, rate, usePage } from './common.jsx'

const dayLabel = (d) => (d ? new Date(d + 'T00:00:00').toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '–')
const STATE = { up: ['ok', 'Up'], down: ['bad', 'Down'], same: ['grey', 'No change'], new: ['info', 'New rate'], removed: ['warn', 'No longer published'], not_read: ['warn', 'Not read on both days'], none: ['grey', 'No rate'] }
const num = (v) => (v == null ? '–' : v.toLocaleString('en-IN'))

export default function CompareDays({ mode, f, theme, askChart, opts }) {
  const stored = (opts.snapshot?.dates || [])                                    // newest first
  const [from, setFrom] = useState(null)
  const [to, setTo] = useState(null)
  const [all, setAll] = useState(false)
  useEffect(() => { setFrom(null); setTo(null) }, [stored.join()])                // a new stored day: back to the two latest days
  const d2 = to || stored[0], d1 = from || stored.find((d) => d < d2) || stored[1]
  const enough = mode === 'live' && stored.length > 1
  const q = usePage('days', mode, { ...f, date: null }, { date_from: d1, date_to: d2, amount: f.amount, tenor: f.tenor, day: f.day }, enough && d1 !== d2)
  if (!enough) return (
    <div className="empty card"><div className="ico"><Icon name="clock" /></div><h2>{mode === 'raw' ? 'Comparing dates needs Live data' : 'One more stored day is needed'}</h2>
      <p>{mode === 'raw' ? 'Raw is one fixed reference set, so it has no history. Switch to Live (top right) to compare two days.' : `Every approved Live refresh stores that day's rates and never overwrites an earlier day. ${stored.length ? `Stored so far: ${dayLabel(stored[0])}.` : 'No day is stored yet.'} After the next day's refresh, both days can be compared here.`}</p></div>)
  return (
    <div className="grid">
      <div className="card card-pad day-pick">
        <div className="field"><label htmlFor="d-from">Earlier day</label>
          <select id="d-from" value={d1} onChange={(e) => setFrom(e.target.value)}>{stored.map((d) => <option key={d} value={d} disabled={d >= d2}>{dayLabel(d)}</option>)}</select></div>
        <Icon name="arrow" size={22} />
        <div className="field"><label htmlFor="d-to">Later day</label>
          <select id="d-to" value={d2} onChange={(e) => { setTo(e.target.value); if (d1 >= e.target.value) setFrom(stored.find((d) => d < e.target.value)) }}>{stored.map((d) => <option key={d} value={d} disabled={d === stored[stored.length - 1]}>{dayLabel(d)}</option>)}</select></div>
        <p className="hint">{stored.length} stored days. Each day is that day's own validated rates; nothing is estimated.</p>
      </div>
      <Shell q={q} h={480}>{(d) => {
        const a = d.sberbank.before, b = d.sberbank.after, t = d.totals
        const A = dayLabel(d.dates.date_from), B = dayLabel(d.dates.date_to)
        const diff = a.rate != null && b.rate != null ? Math.round((b.rate - a.rate) * 1000) / 10 : null
        return (
          <div className="grid">
            <div className="kpis">
              <Kpi accent label="Sberbank rate" sub={`${A}: ${rate(a.rate)}`}>{rate(b.rate)}</Kpi>
              <Kpi label="Sberbank change" tone={diff > 0 ? 'up' : diff < 0 ? 'down' : ''} sub={`${d.selected.band} · ${d.selected.period}`}>{diff === 0 ? '0' : bps(diff)} <small>bps</small></Kpi>
              <Kpi label="Rank" sub={`${A}: ${a.rank ?? '–'} of ${a.ranked}`}>{b.rank ?? '–'} <small>of {b.ranked}</small></Kpi>
              <Kpi label="Market median" sub={`${A}: ${rate(a.median)}`}>{rate(b.median)}</Kpi>
              <Kpi label="Best other bank" sub={`${A}: ${a.best_bank || '–'} ${rate(a.best)}`}>{rate(b.best)}</Kpi>
            </div>
            <ChartBox id="days" spec={d.chart} theme={theme} onAsk={askChart} height={420} subtitle={`${A} (grey) and ${B} (colour). Orange = the rate changed`} />
            <div className="card card-pad"><h3 className="card-title"><Icon name="bank" size={18} />Bank by bank, {d.selected.band}, {d.selected.period}</h3>
              <DataTable rows={d.table} rowClass={(r) => (r.bank === 'Sberbank' ? 'sber' : '')} cols={[
                { key: 'bank', label: 'Bank', render: (v) => <b>{v}</b> },
                { key: 'rate_from', label: A, num: true, render: rate }, { key: 'rate_to', label: B, num: true, render: rate },
                { key: 'change_bps', label: 'Change (bps)', num: true, render: (v) => (v == null ? '–' : v === 0 ? '0' : <b style={{ color: v > 0 ? 'var(--brand-600)' : 'var(--bad)' }}>{bps(v)}</b>) },
                { key: 'state', label: 'Status', render: (v) => <Pill kind={STATE[v][0]}>{STATE[v][1]}</Pill> },
                { key: 'cells_up', label: 'Rates up, all slabs', num: true, render: num }, { key: 'cells_down', label: 'Rates down, all slabs', num: true, render: num }, { key: 'cells_same', label: 'Unchanged', num: true, render: num }]} /></div>
            <div className="card card-pad"><h3 className="card-title"><Icon name="trend" size={18} />Largest changes across all slabs and periods</h3>
              <p className="hint">{t.changed ? `${num(t.changed)} of ${num(t.compared)} compared rates changed at ${t.banks_changed} banks. ${d.n_moves > d.moves.length ? `The largest are listed.` : ''}` : `None of the ${num(t.compared)} compared rates changed.`}{d.not_read.length ? ` Not compared, because not read on one of the days: ${d.not_read.join(', ')}.` : ''}</p>
              {d.moves.length > 0 && <div style={{ marginTop: 10 }}><DataTable max={200} rows={all ? d.moves : d.moves.slice(0, 15)} cols={[
                { key: 'bank', label: 'Bank', render: (v) => <b>{v}</b> }, { key: 'slab', label: 'Deposit amount' }, { key: 'period', label: 'Deposit period' },
                { key: 'rate_from', label: A, num: true, render: rate }, { key: 'rate_to', label: B, num: true, render: rate },
                { key: 'change_bps', label: 'Change (bps)', num: true, render: (v) => <b style={{ color: v > 0 ? 'var(--brand-600)' : 'var(--bad)' }}>{bps(v)}</b> }]} />
                {d.moves.length > 15 && <button className="linkbtn" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>{all ? 'Show the 15 largest' : `Show all ${d.moves.length}`}</button>}</div>}</div>
          </div>)
      }}</Shell>
    </div>
  )
}
