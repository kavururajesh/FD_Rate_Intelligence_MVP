/* Overview tab: headline numbers, key findings, Sberbank's position and the data in use. */
import Icon from '../components/Icon.jsx'
import { LinkCheckButton } from '../components/LinkCheck.jsx'
import MarketFilters from '../components/MarketFilters.jsx'
import { DataTable, Kpi, Pill } from '../components/ui.jsx'
import { fmtDate, periodLabel } from '../util.js'
import { ChartBox, NoPeers, Shell, bps, rate, useAsk, usePage } from './common.jsx'

const POS = { Leader: 'ok', Competitive: 'info', Lagging: 'bad', 'Not comparable': 'grey' }

/** Overview: the headline answer for the selected amount and tenor, key findings, Sberbank's market position and the data in use. */
export default function Overview({ meta, mode, f, setF, opts, theme }) {
  const noPeers = f.banks && f.banks.length === 0
  const q = usePage('overview', mode, f, { amount: f.amount, tenor: f.tenor, day: f.day }, !noPeers)
  const [askChart, askAll, panel] = useAsk(f, mode)
  return (
    <>
      <MarketFilters opts={opts} f={f} setF={setF} show={['amount', 'tenor', 'day', 'policy', 'bank', 'status']} />
      {noPeers ? <NoPeers onAll={() => setF({ ...f, banks: null })} /> : (
        <Shell q={q} h={460}>{(d) => {
          const h = d.headline
          const tenor = d.period.exact ? `exactly ${d.selected.tenor} days` : periodLabel(d.selected.tenor)
          return (
            <div className="grid page-in">
              <div className="hero card">
                <div className="hero-ico"><Icon name="trend" /></div>
                <div className="hero-text">
                  <div className="hero-kicker">{d.selected.band} · {tenor} · {mode === 'live' ? 'Live - official bank pages' : 'Raw - reference data'}{meta.as_of ? ` · Sberbank as of ${meta.as_of}` : ''}</div>
                  <div className="hero-line">{h.sb_rate == null ? <>No Sberbank rate in this view. If its rates are marked as older, switch on <b>Older rates</b> under "Include rates from".</>
                    : <>Sberbank pays <b>{rate(h.sb_rate)}</b> and ranks <b>{h.rank} of {h.ranked}</b> banks{h.peer_median != null && <>, {h.gap_median_bps === 0 ? 'equal to' : <><b>{Math.abs(h.gap_median_bps).toFixed(0)} bps</b> {h.gap_median_bps > 0 ? 'above' : 'below'}</>} the market median of {rate(h.peer_median)}</>}.</>}</div>
                </div>
                <button className="btn" onClick={askAll}><Icon name="sparkle" size={16} />Ask AI about this view</button>
              </div>
              <div className="kpis">
                <Kpi accent label="Sberbank rate" sub={`${d.selected.band} · ${tenor}${meta.as_of ? ` · as of ${meta.as_of}` : ''}`}>{rate(h.sb_rate)}</Kpi>
                <Kpi label="Rank" tip="1 = highest rate among the banks compared" sub={h.ranked ? `out of ${h.ranked} banks` : '–'}>{h.rank ?? '–'}</Kpi>
                <Kpi label="Gap to market median" tip="Sberbank's rate minus the middle rate of the other banks; 100 bps = 1%" tone={h.gap_median_bps > 0 ? 'up' : h.gap_median_bps < 0 ? 'down' : ''} sub={`median ${rate(h.peer_median)}`}>{bps(h.gap_median_bps)} <small>bps</small></Kpi>
                <Kpi label="Increase needed to be #1" tip="Basis points Sberbank would add to match the best other bank (0 = already #1)" sub={h.best_peer ? `best other bank: ${h.best_peer} ${rate(h.peer_max)}` : '–'}>{h.bps_to_lead ?? '–'} <small>bps</small></Kpi>
                <Kpi label="Position" tip="Leader = highest rate; Competitive = close to the market median; Lagging = below it" sub={`#1 in ${h.leads} of ${h.comparable} cases, behind in ${h.lagging}`}><Pill kind={POS[h.position] || 'grey'}>{h.position || '–'}</Pill></Kpi>
              </div>
              <div className="two">
                <div className="card card-pad find-card">
                  <h3 className="card-title"><Icon name="sparkle" size={18} />Key findings</h3>
                  <ol className="find-list">{d.findings.map((t, i) => <li key={i}>{t}</li>)}</ol>
                </div>
                <ChartBox id="position" spec={d.charts.position} theme={theme} onAsk={askChart} height={300} />
              </div>
              <div className="card card-pad">
                <h3 className="card-title"><Icon name="clock" size={18} />Exact rates inside {d.period.label}</h3>
                <p className="hint">{d.period.exact ? `Banks are compared at exactly day ${d.period.compared_at}.` : `Banks are compared at day ${d.period.compared_at} of this period; type an exact day in the filters to read every bank at that day.`} This period covers days {d.period.from_day}-{d.period.to_day}. Below, each bank's published rate for every day range inside this period at {d.selected.band}; days a bank does not publish are not listed.</p>
                <DataTable cols={[{ key: 'bank', label: 'Bank' }, { key: 'text', label: 'Rates by exact days' }]}
                  rows={d.period.banks.map((b) => ({ bank: b.varies ? `${b.bank} (changes inside period)` : b.bank, text: b.ranges.map((r) => `${r.days}: ${r.rate.toFixed(2)}%`).join('  ·  ') }))} />
              </div>
              <div className="card card-pad data-card">
                <div className="data-head"><h3 className="card-title"><Icon name="database" size={18} />Data in this view</h3>{meta.link_check && <LinkCheckButton />}</div>
                <div className="data-meta">
                  <span><Pill kind={mode === 'live' ? 'ok' : 'info'} icon={mode === 'live' ? 'refresh' : 'file'}>{mode === 'live' ? 'Live - bank websites' : 'Raw - reference workbook'}</Pill></span>
                  {meta.as_of && <span>Sberbank rates as of <b>{meta.as_of}</b></span>}
                  <span>Updated <b>{fmtDate(meta.updated)}</b></span>
                  <span><b>{opts.banks.length}</b> banks · <b>{meta.rows.toLocaleString()}</b> published rates</span>
                </div>
                <div className="bank-chips">{opts.banks.map((b) => <span key={b} className={`bank-chip ${b === 'Sberbank' ? 'sber' : ''}`}>{b}</span>)}</div>
              </div>
            </div>
          )
        }}</Shell>)}
      {panel}
    </>
  )
}
