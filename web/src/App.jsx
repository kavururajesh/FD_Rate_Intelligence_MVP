/* App shell: sidebar, the three tabs (Overview, Analytics, AI Assistant) and the global Raw / Live switch. */
import { Component, useCallback, useEffect, useState } from 'react'
import { api } from './api.js'
import Icon from './components/Icon.jsx'
import { useMarketFilters } from './components/MarketFilters.jsx'
import { Empty, Skeleton, ToastHost } from './components/ui.jsx'
import Analytics from './pages/Analytics.jsx'
import Assistant from './pages/Assistant.jsx'
import Calculator from './pages/Calculator.jsx'
import Overview from './pages/Overview.jsx'
import { StampCtx, fmtDate, useQuery, useStored } from './util.js'

// [key, label, icon, subtitle]
const NAV = [
  ['overview', 'Overview', 'grid', 'Where Sberbank stands against the market'],
  ['analytics', 'Analytics', 'chart', 'Compare rates, gaps and pricing options'],
  ['calculator', 'Returns Calculator', 'calc', 'What one deposit earns at every bank'],
  ['assistant', 'AI Assistant', 'sparkle', 'Ask questions in plain English'],
]
const MODES = [['raw', 'Raw', 'The reference workbook shared by the business'], ['live', 'Live', 'Collected from the bank websites by the daily refresh']]
const route = () => (location.hash.replace(/^#\/?/, '').split('/')[0] || 'overview')

class Boundary extends Component {
  state = { error: null }
  static getDerivedStateFromError(error) { return { error } }
  componentDidUpdate(prev) { if (prev.k !== this.props.k && this.state.error) this.setState({ error: null }) }
  render() {
    if (!this.state.error) return this.props.children
    return <Empty icon="alert" title="Something went wrong on this screen" action={<button className="btn primary" onClick={() => location.reload()}>Reload</button>}>{String(this.state.error.message || this.state.error)}</Empty>
  }
}

/** Says where the numbers come from, so a Raw (reference) rate is never read as today's market rate. */
function DataNotice({ meta, mode, opts, f }) {
  if (!meta.has_data) return null
  const snap = opts?.snapshot
  const when = (d) => new Date(d + 'T00:00:00').toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
  const notes = []
  if (mode === 'live' && snap?.warning) notes.push(<div key="w" className="data-notice warn" role="alert"><Icon name="info" size={16} /><span><b>Freshness warning.</b> {snap.warning} These are not today's rates.</span></div>)
  else if (mode === 'live' && snap?.exact && !snap.is_today) notes.push(<div key="h" className="data-notice warn" role="note"><Icon name="info" size={16} /><span><b>Historical view.</b> Rates, rankings and analytics as of <b>{when(snap.data_date)}</b>, exactly as verified on that day. They are not today's rates.</span></div>)
  if (opts && f && f.policy !== 'best') {
    const offers = opts.sber_offers || []
    if (offers.length && !offers.includes(f.policy)) notes.push(<div key="t" className="data-notice" role="note"><Icon name="info" size={16} /><span><b>Sberbank rate: Not Available.</b> Sberbank does not publish a {f.policy === 'noncallable' ? 'non-callable' : 'callable'} deposit, so nothing is substituted. It will appear here automatically once it is officially published.</span></div>)
  }
  return <>{notes}{dataNoticeRest(meta, mode)}</>
}

function dataNoticeRest(meta, mode) {
  if (!meta.has_data) return null
  if (mode === 'raw') return (
    <div className="data-notice warn" role="note"><Icon name="info" size={16} />
      <span><b>Raw = reference data set</b>{meta.as_of ? <> (Sberbank rates as of {meta.as_of})</> : null}, updated from a Live check when the business asks. For the rates read from the banks' websites today, switch to <b>Live</b>.</span></div>)
  if (meta.sber_stale) return (
    <div className="data-notice warn" role="note"><Icon name="info" size={16} />
      <span><b>Sberbank's page could not be read in the last refresh.</b> Its last verified rates{meta.as_of ? <> (as of {meta.as_of})</> : null} are shown only with "Older rates" switched on.</span></div>)
  return null
}

function NoData({ meta, mode, setMode }) {
  const other = mode === 'live' ? 'raw' : 'live'
  return (
    <Empty icon="database" title={mode === 'live' ? 'No Live data yet' : 'The Raw data set is not loaded'}
      action={meta.datasets?.[other]?.has_data && <button className="btn primary" onClick={() => setMode(other)}>Switch to {other === 'raw' ? 'Raw' : 'Live'} data</button>}>
      {mode === 'live' ? 'Live rates appear after the daily scheduled refresh from the bank websites. Meanwhile you can explore the Raw data set.' : 'Place the reference workbook in samples/ and restart the application.'}
    </Empty>
  )
}

export default function App() {
  const [page, setPage] = useState(route())
  const [theme, setTheme] = useStored('fd.theme', window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
  const [stored, setMode] = useStored('fd.mode', null)
  const { data: first } = useQuery(() => api.meta(), [])
  const mode = stored || first?.default_mode || 'raw'
  const { data: meta, error, reload } = useQuery(() => api.meta(mode), [mode])
  const [f, setF] = useMarketFilters()
  const fresh = meta?.mode === mode && meta?.has_data                   // only once the selected data set's own state has loaded
  const { data: opts } = useQuery(() => (fresh ? api.mOptions(mode, mode === 'live' ? f.date : null) : Promise.resolve(null)), [mode, fresh, f.date])
  useEffect(() => { document.documentElement.dataset.theme = theme }, [theme])
  useEffect(() => { const h = () => setPage(route()); window.addEventListener('hashchange', h); return () => window.removeEventListener('hashchange', h) }, [])
  const switchMode = useCallback((m) => setMode(m), [setMode])

  if (error && !meta) return <div style={{ padding: 40 }}><Empty icon="alert" title="Cannot reach the application" action={<button className="btn primary" onClick={reload}>Try again</button>}>{error.message}</Empty></div>
  if (!meta) return <div style={{ padding: 40 }}><Skeleton h={500} /></div>

  const cur = NAV.find((n) => n[0] === page) || NAV[0]
  const ds = meta.datasets || {}
  const ready = fresh && opts
  const Page = { overview: Overview, analytics: Analytics, calculator: Calculator, assistant: Assistant }[cur[0]]
  const snap = opts?.snapshot
  const typeName = { callable: 'Callable deposits', noncallable: 'Non-callable deposits', best: 'Best rate of each bank' }[f.policy] || ''
  const stamp = mode === 'raw' ? `${typeName} · Raw reference data` : `${typeName} · rates as of ${snap?.data_date || '–'}${snap?.warning ? ' (last verified, not today)' : snap?.exact && !snap.is_today ? ' (historical)' : ''}`
  return (
    <StampCtx.Provider value={stamp}>
    <ToastHost>
      <div className="app">
        <aside className="sidebar" aria-label="Main navigation">
          <div className="brand"><div className="logo">S</div><div><b>Sberbank India</b><span>FD Rate Intelligence</span></div></div>
          <nav className="nav">{NAV.map(([k, label, icon]) => (
            <a key={k} href={`#/${k}`} className={cur[0] === k ? 'active' : ''} aria-current={cur[0] === k ? 'page' : undefined}><Icon name={icon} />{label}</a>))}</nav>
          <div className="side-foot">
            <div className="row"><span className={`dot ${meta.llm_offline ? 'amber' : ''}`} /><span>{meta.llm_offline ? 'AI: basic mode (GigaChat not connected)' : 'AI: GigaChat connected'}</span></div>
            <div className="row"><Icon name="database" size={15} /><span>{mode === 'live' ? 'Data: Live bank websites' : 'Data: reference workbook'}</span></div>
          </div>
        </aside>
        <div className="main">
          <header className="topbar">
            <div className="grow"><h1>{cur[1]}</h1>
              <div className="sub">{meta.has_data ? <>{meta.as_of ? <>Sberbank rates as of <b>{meta.as_of}</b> · </> : null}{mode === 'live' ? 'Live' : 'Raw'} data updated {fmtDate(meta.updated)} · {meta.banks} rate tables</> : cur[3]}</div></div>
            <div className="seg" role="group" aria-label="Data set">{MODES.map(([k, label, tip]) => (
              <button key={k} className={mode === k ? 'on' : ''} aria-pressed={mode === k} title={`${tip}${ds[k]?.has_data ? '' : ' (no data yet)'}`} onClick={() => switchMode(k)}>
                <span className={`dot ${ds[k]?.has_data ? '' : 'amber'}`} />{label}</button>))}</div>
            <button className="btn ghost icon-only" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'} title="Switch theme"><Icon name={theme === 'dark' ? 'sun' : 'moon'} /></button>
          </header>
          <DataNotice meta={meta} mode={mode} opts={opts} f={f} />
          <main className={cur[0] === 'assistant' ? '' : 'content'}>
            <Boundary k={cur[0]}>
              {cur[0] !== 'assistant' && !meta.has_data ? <NoData meta={meta} mode={mode} setMode={switchMode} />
                : cur[0] !== 'assistant' && !ready ? <Skeleton h={500} />
                  : <Page meta={meta} theme={theme} mode={mode} setMode={switchMode} f={f} setF={setF} opts={opts} />}
            </Boundary>
          </main>
        </div>
        <nav className="mobile-nav" aria-label="Main navigation">{NAV.map(([k, label, icon]) => <a key={k} href={`#/${k}`} className={cur[0] === k ? 'active' : ''}><Icon name={icon} />{label}</a>)}</nav>
      </div>
    </ToastHost>
    </StampCtx.Provider>
  )
}
