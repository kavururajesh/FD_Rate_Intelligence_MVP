/* Helpers shared by the pages: chart box, loading and empty states. */
import { useContext, useEffect, useState } from 'react'
import { api } from '../api.js'
import AskPanel, { AskButton } from '../components/Ask.jsx'
import { HelpButton } from '../components/Help.jsx'
import Icon from '../components/Icon.jsx'
import { marketParams } from '../components/MarketFilters.jsx'
import { ChartCard, Empty, Skeleton } from '../components/ui.jsx'
import { StampCtx, useQuery } from '../util.js'

export const CHART_H = 360                     // one height for every line / bar chart, so cards line up

export const rate = (v) => (v == null ? 'Not Available' : `${(+v).toFixed(2)}%`)  // no published rate for this deposit type / amount / period
export const bps = (v) => (v == null ? '–' : `${v > 0 ? '+' : ''}${(+v).toFixed(0)}`)

/** Fetch one market view with the global filters + the Raw / Live data set. */
export function usePage(name, mode, f, extra = {}, enabled = true) {
  const p = { ...marketParams(f, mode), ...extra }
  return useQuery(() => (enabled ? api.m(name, p) : Promise.resolve(null)), [name, JSON.stringify(p), enabled])
}

/** Ask AI wired to the page: the same filters and data set as the charts. Changing a filter closes the panel. */
export function useAsk(f, mode, extra = {}) {
  const [target, setTarget] = useState(null)
  const params = { ...marketParams(f, mode), ...extra }
  const key = JSON.stringify([params, f.amount, f.tenor])
  useEffect(() => { setTarget(null) }, [key])
  const panel = target && <AskPanel scope={target.scope} chart={target.chart} params={params} amount={f.amount} tenor={f.tenor} onClose={() => setTarget(null)} />
  return [(chart) => setTarget({ scope: 'chart', chart }), () => setTarget({ scope: 'dashboard' }), panel]
}

/** A chart card with Help (?) and Ask AI in the top-right corner. */
export function ChartBox({ id, spec: raw, theme, onAsk, height = CHART_H, subtitle, onPoint, drill }) {
  const stamp = useContext(StampCtx)
  const spec = raw && stamp ? { ...raw, stamp } : raw
  if (!spec) return <div className="card card-pad"><Skeleton h={height} /></div>
  // no value at all (for example Sberbank has only older rates in this data set): say why, never show an empty chart
  const empty = spec.series?.length > 0 && spec.series.every((s) => (s.values || []).every((v) => v == null) && !(s.segments || []).length)
  if (empty) return (
    <div className="card card-pad"><h3>{spec.title}</h3>
      <Empty icon="info" title="No rates for these filters">
        Nothing to show for this choice. If Sberbank or a bank has only older rates in this data set, switch on <b>Older rates</b> under "Include rates from".
      </Empty></div>)
  return <ChartCard spec={spec} theme={theme} height={height} subtitle={subtitle} onPoint={onPoint} drill={drill}
    actions={<><HelpButton id={id} /><AskButton onClick={() => onAsk(spec)} /></>} />
}

/** Loading / error / content wrapper for one data request. */
export function Shell({ q, children, h = 320 }) {
  if (q.error && !q.data) return <Empty icon="alert" title={q.error.status === 404 ? 'No data for these filters' : 'Could not load this view'}
    action={<button className="btn primary" onClick={q.reload}>Try again</button>}>{q.error.message}</Empty>
  if (!q.data) return <Skeleton h={h} />
  return <div style={{ opacity: q.loading ? 0.6 : 1, transition: 'opacity .2s' }}>{children(q.data)}</div>
}

export function NoPeers({ onAll }) {
  return <Empty icon="bank" title="No banks selected to compare" action={<button className="btn primary" onClick={onAll}><Icon name="check" size={16} />Select all banks</button>}>
    Choose at least one bank in "Banks to compare" above.</Empty>
}
