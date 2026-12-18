/* Returns calculator: one deposit (exact amount and days) at Sberbank and at every other bank that publishes a rate for it. */
import { useEffect, useState } from 'react'
import Icon from '../components/Icon.jsx'
import MarketFilters, { marketParams } from '../components/MarketFilters.jsx'
import { api } from '../api.js'
import { useDebounced, useQuery, useStored } from '../util.js'
import { Shell, rate } from './common.jsx'

const CR = 1e7, LAKH = 1e5
const inr = (v) => `₹${Math.round(v).toLocaleString('en-IN')}`
const words = (v) => (v >= CR ? `₹${+(v / CR).toFixed(4)} crore` : `₹${+(v / LAKH).toFixed(2)} lakh`)
const AMOUNTS = [[50 * LAKH, '₹50 L'], [CR, '₹1 Cr'], [3 * CR, '₹3 Cr'], [5 * CR, '₹5 Cr'], [10 * CR, '₹10 Cr'], [23 * CR, '₹23 Cr'], [25 * CR, '₹25 Cr'], [50 * CR, '₹50 Cr'], [100 * CR, '₹100 Cr']]
const DAYS = [[7, '7d'], [30, '30d'], [90, '90d'], [181, '181d'], [365, '1yr'], [730, '2yr'], [1095, '3yr'], [1825, '5yr'], [3650, '10yr']]

export default function Calculator({ mode, f, setF, opts }) {
  const [amt, setAmt] = useStored('fd.calc.amt', 23 * CR)
  const [days, setDays] = useStored('fd.calc.days', 365)
  const [unit, setUnit] = useState('days')
  const [text, setText] = useState(String(days))
  const [method, setMethod] = useStored('fd.calc.method', 'simple')
  useEffect(() => { setText(unit === 'years' ? String(+(days / 365).toFixed(2)) : String(days)) }, [days, unit])
  const badAmt = !(amt >= LAKH && amt <= 1e4 * CR), badDays = !(days >= 7 && days <= 3650)
  const p = useDebounced(JSON.stringify({ ...marketParams(f, mode), rupees: amt, days, method }), 250)
  const q = useQuery(() => (badAmt || badDays ? Promise.resolve(null) : api.m('returns', JSON.parse(p))), [p])
  const typeDays = (v) => { setText(v); const n = Math.round(+v * (unit === 'years' ? 365 : 1)); if (v !== '' && Number.isFinite(n)) setDays(n) }
  return (
    <>
      <MarketFilters opts={opts} f={f} setF={setF} show={['policy', 'bank', 'status']} />
      <div className="grid page-in">
        <div className="calc">
          <div className="card card-pad calc-in">
            <h3 className="card-title"><Icon name="calc" size={18} />Your deposit</h3>
            <div className="field"><label htmlFor="c-amt">Deposit amount</label>
              <div className="calc-amt"><span>₹</span><input id="c-amt" inputMode="numeric" value={amt ? amt.toLocaleString('en-IN') : ''} onChange={(e) => setAmt(+e.target.value.replace(/\D/g, '').slice(0, 12) || 0)} /></div>
              <div className={`hint ${badAmt ? 'calc-bad' : ''}`}>{badAmt ? 'Enter an amount between ₹1 lakh and ₹10,000 crore' : `= ${words(amt)}`}</div>
              <div className="quick">{AMOUNTS.map(([v, l]) => <button key={v} className={`chip ${amt === v ? 'on' : ''}`} onClick={() => setAmt(v)}>{l}</button>)}</div></div>
            <div className="field"><label htmlFor="c-days">Deposit period</label>
              <div className="calc-days"><input id="c-days" inputMode="decimal" value={text} onChange={(e) => typeDays(e.target.value)} />
                <select aria-label="Unit" value={unit} onChange={(e) => setUnit(e.target.value)}><option value="days">Days</option><option value="years">Years</option></select></div>
              <div className={`hint ${badDays ? 'calc-bad' : ''}`}>{badDays ? 'Enter a period between 7 days and 10 years' : `Read at exactly ${days} days`}</div>
              <div className="quick">{DAYS.map(([v, l]) => <button key={v} className={`chip ${days === v ? 'on' : ''}`} onClick={() => setDays(v)}>{l}</button>)}</div></div>
            <div className="field"><span className="lbl">Interest</span>
              <div className="quick"><button className={`chip ${method === 'simple' ? 'on' : ''}`} onClick={() => setMethod('simple')}>Simple interest</button><button className={`chip ${method === 'quarterly' ? 'on' : ''}`} onClick={() => setMethod('quarterly')} title="Every completed quarter is added to the deposit. Up to 180 days both methods give the same result">Compounded quarterly</button></div></div>
          </div>
          {badAmt || badDays ? <div className="card card-pad"><p className="hint">Enter a valid amount and period to see the result.</p></div> : (
            <Shell q={q} h={380}>{(d) => (d.sberbank ? (
              <div className="calc-out">
                <div className="calc-top"><div><span>Amount at maturity with Sberbank</span><b>{inr(d.sberbank.maturity)}</b></div><div><span>Deposit rate</span><b>{rate(d.sberbank.rate)}</b></div></div>
                <div className="calc-gain"><b>+ {inr(d.sberbank.net)}</b> net gain, after {d.tds_pct}% TDS</div>
                <dl><div><dt>Principal</dt><dd>{inr(d.rupees)}</dd></div><div><dt>Gross interest</dt><dd>{inr(d.sberbank.interest)}</dd></div><div><dt>TDS withheld {d.tds_pct}%</dt><dd>- {inr(d.sberbank.tds)}</dd></div>
                  <div><dt>Sberbank slab used</dt><dd>{d.sberbank.bank_slab} · {d.sberbank.bank_period}</dd></div><div><dt>Position</dt><dd>{d.sberbank.rank} of {d.eligible.length} banks</dd></div></dl>
              </div>) : (
              <div className="calc-out none"><Icon name="info" size={26} /><b>Sberbank rate: Not Available</b><p>{d.sberbank_reason}. Nothing is substituted. The other banks are listed below.</p></div>))}</Shell>)}
        </div>
        {q.data && !badAmt && !badDays && <Ranking d={q.data} />}
      </div>
    </>
  )
}

function Ranking({ d }) {
  const top = Math.max(...d.eligible.map((x) => x.net), 1)
  const wide = d.eligible.filter((x) => x.slab_min !== x.slab_max).length
  return (
    <div className="card card-pad">
      <h3 className="card-title"><Icon name="bank" size={18} />{d.eligible.length} {d.eligible.length === 1 ? 'bank' : 'banks'} with a published rate for {words(d.rupees)} for {d.days} days</h3>
      {d.eligible.length === 0 ? <p className="hint">No bank publishes a rate for this amount and period in this data.</p> : (
        <div className="rank" role="list">
          {d.eligible.map((x) => (
            <div key={x.bank} role="listitem" className={`rank-row ${x.bank === 'Sberbank' ? 'sber' : ''}`}>
              <span className="rank-n">{x.rank}</span>
              <div className="rank-bank"><b>{x.bank}</b><small>{x.bank_slab} · {x.bank_period}</small></div>
              <div className="rank-bar"><i style={{ width: `${Math.max(1.5, (x.net / top) * 100)}%` }} /></div>
              <div className="rank-rate"><b>{rate(x.rate)}</b><small>{x.slab_min !== x.slab_max ? `${d.slab}: ${x.slab_min.toFixed(2)} – ${x.slab_max.toFixed(2)}%` : `one rate in ${d.slab}`}</small></div>
              <div className="rank-net"><b>+ {inr(x.net)}</b><small>{x.vs_sberbank == null || x.bank === 'Sberbank' ? `maturity ${inr(x.maturity)}` : x.vs_sberbank === 0 ? 'same as Sberbank' : `${x.vs_sberbank > 0 ? '+' : '-'} ${inr(Math.abs(x.vs_sberbank))} vs Sberbank`}</small></div>
            </div>))}
        </div>)}
      {d.not_eligible.length > 0 && <div className="not-elig"><b>No rate in this data for this deposit</b>{d.not_eligible.map((x) => <span key={x.bank}><b>{x.bank}</b> {x.reason.replace('Rs ', '₹')}</span>)}</div>}
      <p className="hint calc-foot">Net gain = interest minus {d.tds_pct}% TDS, {d.method === 'quarterly' ? 'compounded every completed quarter for deposits over 180 days' : 'simple interest, actual days / 365'}. Each bank's own published slab is used for this exact amount and number of days.{wide ? ` ${wide} bank${wide > 1 ? 's' : ''} pay${wide > 1 ? '' : 's'} more than one rate within ${d.slab}; the lowest and highest are shown next to the exact rate.` : ''} Estimate only; the bank confirms the final terms.</p>
    </div>
  )
}
