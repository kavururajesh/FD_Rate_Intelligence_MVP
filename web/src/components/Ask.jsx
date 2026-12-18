/* Ask AI panel: questions about one chart, answered from that chart's data and the current filters. */
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import Icon from './Icon.jsx'
import { Drawer, Pill } from './ui.jsx'

/** Side panel for questions. scope='chart' sends the chart's own data; scope='dashboard' sends the whole filtered picture. */
export default function AskPanel({ scope, chart, params, amount, tenor, onClose }) {
  const [q, setQ] = useState('')
  const [log, setLog] = useState([])
  const [busy, setBusy] = useState(false)
  const end = useRef(null)
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [log, busy])
  const ideas = scope === 'chart'
    ? ['What does this chart tell me?', 'Where is the biggest gap?', 'Which tenors need attention first?']
    : ['Where are we lagging most?', 'How do we compare at the selected amount and tenor?', 'What should the RM team look at first?']
  const ask = async (text) => {
    const question = (text ?? q).trim()
    if (!question || busy) return
    setQ(''); setBusy(true); setLog((l) => [...l, { role: 'user', text: question }])
    try {
      const r = await api.mAsk({ question, scope, chart: scope === 'chart' ? chart : undefined, amount, tenor, ...params })
      setLog((l) => [...l, { role: 'ai', ...r }])
    } catch (e) { setLog((l) => [...l, { role: 'ai', text: e.message, error: true }]) } finally { setBusy(false) }
  }
  return (
    <Drawer title={scope === 'chart' ? 'Ask about this chart' : 'Ask about this dashboard'} subtitle={scope === 'chart' ? chart?.title : 'Uses the filters you have selected'} onClose={onClose}>
      <div className="ask-log">
        {log.length === 0 && <div className="hint">Answers use only numbers computed from the current data. Try one of these:</div>}
        {log.length === 0 && <div className="quick">{ideas.map((i) => <button key={i} className="chip" onClick={() => ask(i)}>{i}</button>)}</div>}
        {log.map((m, i) => m.role === 'user'
          ? <div key={i} className="bubble me">{m.text}</div>
          : <div key={i} className={`bubble ai ${m.error ? 'err' : ''}`}><p>{m.text}</p>
            {!m.error && <div className="meta">{m.engine === 'llm' ? <Pill kind="ok" icon="check">AI · figures verified</Pill> : <Pill kind="info">Computed facts</Pill>}{m.note && <span className="hint"> {m.note}</span>}</div>}</div>)}
        {busy && <div className="bubble ai"><span className="hint">Thinking…</span></div>}
        <div ref={end} />
      </div>
      <form className="ask-form" onSubmit={(e) => { e.preventDefault(); ask() }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask in plain English…" maxLength={600} aria-label="Your question" />
        <button className="btn primary" disabled={busy || !q.trim()}><Icon name="send" size={16} />Ask</button>
      </form>
    </Drawer>
  )
}

export const AskButton = ({ onClick, label = 'Ask AI' }) => <button className="btn sm" onClick={onClick} title="Ask a question about this"><Icon name="sparkle" size={15} />{label}</button>
