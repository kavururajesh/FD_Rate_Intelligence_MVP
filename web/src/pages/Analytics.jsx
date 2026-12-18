/* Analytics tab: 10 charts in 4 sub-tabs with drill-down, plus the two-day comparison. */
import { useState } from 'react'
import Icon from '../components/Icon.jsx'
import MarketFilters from '../components/MarketFilters.jsx'
import { DataTable, Drawer, Pill, Tabs, useToast } from '../components/ui.jsx'
import { labelToDays, periodLabel, useDebounced, useStored } from '../util.js'
import CompareDays from './CompareDays.jsx'
import { ChartBox, NoPeers, Shell, bps, rate, useAsk, usePage } from './common.jsx'

const TABS = [['position', 'Market position'], ['banks', 'Bank comparison'], ['sber', 'Sberbank pricing'], ['pricing', 'Pricing what-if'], ['days', 'Compare dates']]
const FILTERS = ['amount', 'tenor', 'policy', 'bank', 'status']
const HINT = { period: 'Click a period to drill into it', cell: 'Click a cell to drill into that amount and period', size: 'Click a bar to drill into that deposit size', bank: "Click a bank for its rates at every period" }

/** '90d' -> 90, '1y' -> 365, '540d' -> 540 (the chart axis labels). */
const toDays = labelToDays

/* ---------- 1. Market position: Sberbank vs the market across periods + the amount x period gap heatmap ---------- */
function Position({ mode, f, theme, askChart, drill }) {
  const q = usePage('overview', mode, f, { amount: f.amount, tenor: f.tenor })
  return <Shell q={q}>{(d) => (
    <div className="grid">
      <ChartBox id="curve" spec={d.charts.curve} theme={theme} onAsk={askChart} onPoint={drill.period} subtitle={HINT.period} />
      <ChartBox id="heatmap" spec={d.charts.heatmap} theme={theme} onAsk={askChart} height={null} onPoint={drill.cell} subtitle={HINT.cell} />
    </div>)}</Shell>
}

/* ---------- 2. Bank comparison: every bank by period, banks at one amount + period, rate ladder ---------- */
function BankDrill({ bank, detail, onClose }) {
  const sb = detail.series.find((s) => s.name === 'Sberbank corporate')
  const me = detail.series.find((s) => s.name === bank)
  const rows = detail.x.map((p, i) => ({ period: periodLabel(toDays(p) || 0) || p, bank: me?.values[i], sber: sb?.values[i], gap: me?.values[i] != null && sb?.values[i] != null ? Math.round((sb.values[i] - me.values[i]) * 100) : null }))
  const cols = [{ key: 'period', label: 'Deposit period' }, { key: 'bank', label: bank, num: true, render: rate }, { key: 'sber', label: 'Sberbank', num: true, render: rate },
    { key: 'gap', label: 'Sberbank vs this bank (bps)', num: true, render: (v) => (v == null ? '–' : <b style={{ color: v >= 0 ? 'var(--brand-600)' : 'var(--bad)' }}>{bps(v)}</b>) }]
  return <Drawer title={`${bank}: every period`} subtitle={`${detail.title.replace('All banks by period, ', '')} · green = Sberbank pays more`} onClose={onClose}><DataTable cols={cols} rows={rows} /></Drawer>
}

function Banks({ mode, f, theme, askChart, drill }) {
  const cmp = usePage('compare', mode, f, { amount: f.amount, tenor: f.tenor })
  const all = usePage('pricing', mode, f, { amount: f.amount, tenor: f.tenor })
  const lad = usePage('slabs', mode, f, { amount: f.amount, tenor: f.tenor, scope: 'bucket' })
  const [bank, setBank] = useState(null)
  const cols = [
    { key: 'bank', label: 'Bank', render: (v) => <b>{v}</b> }, { key: 'product', label: 'Product' },
    { key: 'rate', label: 'Rate', num: true, render: rate }, { key: 'rank', label: 'Rank', num: true, render: (v) => (v == null || Number.isNaN(v) ? '–' : v) },
    { key: 'gap_bps', label: 'Sberbank vs this bank (bps)', num: true, render: bps },
    // more than one rate inside the slab: show the bank's exact sub-ranges, never one misleading number
    { key: 'bucket_rate_min', label: 'Lowest in range', num: true, render: rate }, { key: 'bucket_rate_max', label: 'Highest in range', num: true, render: rate },
    { key: 'bucket_rates', label: 'Within this amount range', render: (v, r) => (v > 1 ? <Pill kind="warn" icon="info">{r.bucket_detail || `varies ${r.bucket_rate_min.toFixed(2)}–${r.bucket_rate_max.toFixed(2)}%`}</Pill> : v === 1 ? <span className="hint">one rate</span> : '–') },
  ]
  return (
    <div className="grid">
      <Shell q={all}>{(d) => <ChartBox id="allbanks" spec={d.charts.detail} theme={theme} onAsk={askChart} height={460} onPoint={drill.period} subtitle={HINT.period} />}</Shell>
      <div className="two">
        <Shell q={cmp}>{(d) => <ChartBox id="bars" spec={d.chart} theme={theme} onAsk={askChart} height={420} drill={all.data?.charts.detail} onPoint={(b) => b !== 'Sberbank corporate' && setBank(b)} subtitle={HINT.bank} />}</Shell>
        <Shell q={lad}>{(d) => <ChartBox id="ladder" spec={d.chart} theme={theme} onAsk={askChart} height={420} subtitle="Hover a step for the band exactly as the bank publishes it" />}</Shell>
      </div>
      <Shell q={cmp}>{(d) => (
        <details className="card card-pad"><summary><b>Bank by bank, {d.selected.band}</b> - exact rates, and where a bank's rate changes within the range</summary>
          <div style={{ marginTop: 10 }}><DataTable cols={cols} rows={d.table} onRow={(r) => r.bank !== 'Sberbank' && setBank(r.bank)} /></div></details>)}</Shell>
      {bank && all.data && <BankDrill bank={bank} detail={all.data.charts.detail} onClose={() => setBank(null)} />}
    </div>
  )
}

/* ---------- 3. Sberbank pricing: Sberbank's own rate card - by deposit size, and one curve per size ---------- */
function SberPricing({ mode, f, theme, askChart, drill }) {
  const q = usePage('pricing', mode, f, { amount: f.amount, tenor: f.tenor })
  return <Shell q={q}>{(d) => (
    <div className="two">
      <ChartBox id="bysize" spec={d.charts.by_size} theme={theme} onAsk={askChart} height={430} onPoint={drill.size} subtitle={HINT.size} />
      <ChartBox id="sizecurves" spec={d.charts.size_curves} theme={theme} onAsk={askChart} height={430} onPoint={drill.period} subtitle={HINT.period} />
    </div>)}</Shell>
}

/* ---------- 4. Pricing what-if: increase needed to be #1 + the simulator (rank and cost) ---------- */
function Pricing({ mode, f, theme, askChart, drill, adj, setAdj, sim }) {
  const dAdj = useDebounced(adj, 200)
  const cur = usePage('curves', mode, f, { amount: f.amount })
  const q = usePage('simulate', mode, f, { amount: f.amount, tenor: f.tenor, adj_bps: dAdj })
  return (
    <div className="grid">
      <Shell q={cur}>{(d) => <ChartBox id="leadcost" spec={d.charts.lead_cost} theme={theme} onAsk={askChart} onPoint={drill.period} subtitle={HINT.period} />}</Shell>
      <div className="card card-pad sim">
        <div className="sim-head"><div><h3 className="card-title"><Icon name="sliders" size={18} />What if Sberbank changed its rate?</h3>
          <p className="hint">Move the slider to try a higher or lower Sberbank rate. Nothing is saved - it only shows the effect on rank and cost for the selected amount.</p></div>
          <div className="sim-val"><b>{adj > 0 ? '+' : ''}{adj}</b> bps</div></div>
        <input type="range" min={sim.min} max={sim.max} step={sim.step} value={adj} onChange={(e) => setAdj(+e.target.value)} aria-label="Rate change in basis points" />
        <div className="quick">{[-50, 0, 25, 50, 100].map((v) => <button key={v} className={`chip ${adj === v ? 'on' : ''}`} onClick={() => setAdj(v)}>{v > 0 ? '+' : ''}{v} bps</button>)}</div>
      </div>
      <Shell q={q}>{(d) => (
        <div className="two">
          <ChartBox id="simrank" spec={d.charts.rank} theme={theme} onAsk={askChart} onPoint={drill.period} subtitle={HINT.period} />
          <ChartBox id="simcost" spec={d.charts.cost} theme={theme} onAsk={askChart} onPoint={drill.period} subtitle={HINT.period} />
        </div>)}</Shell>
    </div>
  )
}

/** Analytics: the 10 most useful comparison charts in four tabs. One filter bar drives every chart and every Ask AI answer;
 *  clicking a chart drills into it (sets the period / amount filter), so every other chart follows. */
export default function Analytics({ mode, f, setF, opts, theme }) {
  const [tab, setTab] = useStored('fd.mvp.tab', 'position')
  const [adj, setAdj] = useState(0)
  const toast = useToast()
  const noPeers = f.banks && f.banks.length === 0
  const [askChart, , panel] = useAsk(f, mode, tab === 'pricing' ? { adj_bps: adj } : {})
  const bands = opts.amount_bands || []
  const nearTenor = (d) => (opts.tenors.find((t) => d >= t.band_lo && d <= t.band_hi) || opts.tenors.reduce((a, t) => (Math.abs(t.days - d) < Math.abs(a.days - d) ? t : a), opts.tenors[0])).days
  const drill = {
    period: (label) => { const d = toDays(label); if (d == null) return; const t = nearTenor(d); setF({ ...f, tenor: t }); toast(`Drilled into ${periodLabel(t)} - every chart and Ask AI now use it`) },
    size: (label) => { const b = bands.find((x) => x.label === label); if (!b) return; setF({ ...f, amount: b.value }); toast(`Drilled into ${b.label}`) },
    cell: (label, p) => {
      const b = bands.find((x) => x.label === p?.y); const d = toDays(p?.x); if (!b || d == null) return
      const t = nearTenor(d); setF({ ...f, amount: b.value, tenor: t }); setTab('banks'); toast(`Drilled into ${b.label}, ${periodLabel(t)}: every bank compared`)
    },
  }
  const props = { mode, f, theme, askChart, drill }
  return (
    <>
      <MarketFilters opts={opts} f={f} setF={setF} show={tab === 'days' ? [...FILTERS, 'nodate', 'day'] : FILTERS} />
      <Tabs tabs={TABS} value={tab} onChange={setTab} />
      {noPeers ? <NoPeers onAll={() => setF({ ...f, banks: null })} /> : (
        <div className="page-in" key={tab}>
          {tab === 'days' && <CompareDays {...props} opts={opts} />}
          {tab === 'position' && <Position {...props} />}
          {tab === 'banks' && <Banks {...props} />}
          {tab === 'sber' && <SberPricing {...props} />}
          {tab === 'pricing' && <Pricing {...props} adj={adj} setAdj={setAdj} sim={opts.simulator || { min: -100, max: 300, step: 5 }} />}
        </div>)}
      {panel}
    </>
  )
}
