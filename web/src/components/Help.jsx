/* Help (?) text for every chart: what it shows, how it is calculated and how to read it. */
import { useState } from 'react'
import Icon from './Icon.jsx'
import { Modal } from './ui.jsx'

const BPS = '1 basis point (bp) = 0.01%, so 100 bps = 1%.'

/** Plain-English help for every chart: what it shows, how it is calculated, which filters apply, how to read it. */
export const HELP = {
  position: {
    title: 'Where Sberbank stands',
    what: 'How Sberbank compares with the other banks across every deposit amount and period in the data.',
    how: 'For each amount and period, Sberbank is the Leader if it pays at least as much as the best other bank, Competitive if it is within 0.25% of the market median, otherwise Lagging. "Not comparable" means a rate is missing for that case.',
    filters: 'Deposit type, banks to compare and "Include rates from". Amount and period do not change it - it covers all of them.',
    read: 'A large green Leader share means Sberbank is the most attractive bank in many cases; a large red Lagging share shows where pricing needs attention.',
  },
  days: {
    title: 'Rates on two days',
    what: 'What every bank paid on two stored days for the same deposit amount and period.',
    how: "Each day is read from its own stored snapshot, with each bank's exact published rate. A bank that was not read on one of the days is left out of the comparison, never shown as unchanged.",
    filters: 'The two days, deposit amount, deposit period, deposit type and banks to compare.',
    read: 'Grey is the earlier day. On the later day, green is Sberbank, orange is a bank whose rate changed and grey-green is a bank whose rate stayed the same.',
  },
  curve: {
    title: 'Sberbank vs other banks by period',
    what: "Sberbank's rate for every deposit period at the selected amount, next to the market median, the best other bank and the lowest other bank.",
    how: "Each bank's rate is its exact published rate for a typical deposit in the selected range (e.g. ₹11.5 Cr for ₹10–12.5 Cr). The market median is the middle rate of the other banks. Nothing is averaged.",
    filters: 'Deposit amount, deposit type, banks to compare and "Include rates from".',
    read: 'Where the green Sberbank line is above the orange "best other bank" line, Sberbank pays the most; below the dashed median line, it pays less than most banks.',
  },
  heatmap: {
    title: 'Sberbank vs the market median',
    what: 'Every deposit amount (rows) and period (columns) on one screen, coloured by how far Sberbank is above or below the market median.',
    how: `Sberbank's rate minus the market median rate, in basis points. ${BPS}`,
    filters: 'Deposit type, banks to compare and "Include rates from". It always shows all amounts and periods.',
    read: 'Green: Sberbank pays more than the market. Red: less. The darker the colour, the bigger the difference.',
  },
  allbanks: {
    title: 'All banks by period',
    what: 'Every selected bank side by side at every period where a bank changes its rate (7 days ... 5 years, including 60, 75, 89, 90, 91 and 120 days), for the selected amount. Sberbank is the thick green line.',
    how: "Each point is the bank's exact published rate for a typical deposit in the range (e.g. ₹11.5 Cr for ₹10–12.5 Cr); nothing is averaged. The finding names the period where Sberbank loses the lead, if it does.",
    filters: 'Deposit amount, deposit type, banks to compare and "Include rates from".',
    read: "Where the green line is on top, Sberbank pays the most for that period. Watch the step between 90 and 91 days. Click a bank in the legend to hide or show it; click a period to drill into it.",
  },
  bysize: {
    title: 'Sberbank rate by deposit size',
    what: "Sberbank's own rate for each deposit size at the selected period.",
    how: "Sberbank's exact published rate for a typical deposit in each amount range. The finding gives the gap between the smallest and the largest deposits in percentage points.",
    filters: 'Deposit period. (The amount filter is not used - every size is shown.)',
    read: 'A steep staircase means pricing strongly favours large balances; a very short first bar (red) shows the small-deposit weak spot. Click a bar to drill into that size.',
  },
  sizecurves: {
    title: 'Sberbank rate by period, for each deposit size',
    what: "Sberbank's rate at every period, one line per deposit size.",
    how: "Sberbank's exact published rates; nothing is averaged. The red line is the smallest size, the darkest green the largest.",
    filters: 'None of the amount / period filters - this shows the whole Sberbank rate card.',
    read: 'Gaps between the red line and the others show where small balances lose out (e.g. 181-240 days); where the dark green line drops shows when large-ticket pricing stops.',
  },
  bars: {
    title: 'Rates by bank',
    what: 'Every bank side by side for the selected amount and period, highest rate first.',
    how: "Each bar is the bank's exact published rate for a typical deposit in the selected range. If a bank has more than one rate within the range, the note under the chart and the table below show its exact sub-ranges.",
    filters: 'Deposit amount, deposit period, deposit type, banks to compare and "Include rates from".',
    read: 'Sberbank is the green bar. Any bar longer than it is a bank paying more for this deposit.',
  },
  ladder: {
    title: "Each bank's published rates across the range",
    what: 'Every rate each bank publishes within the selected amount range, drawn as steps by deposit amount.',
    how: 'Each step is one rate band exactly as the bank publishes it. If a bank has two or three different rates within the range, you see each one - nothing is averaged or merged.',
    filters: 'Deposit amount (which range), deposit period, deposit type, banks to compare and "Include rates from".',
    read: 'A line that steps up or down means that bank changes its rate at that amount. Hover a step to see the band as the bank publishes it.',
  },
  leadcost: {
    title: 'Increase needed to be #1',
    what: 'How many basis points Sberbank would have to add, at each period, to match the best other bank for the selected amount.',
    how: `Best other bank's rate minus Sberbank's rate; zero where Sberbank is already #1. ${BPS}`,
    filters: 'Deposit amount, deposit type, banks to compare and "Include rates from".',
    read: 'No bar (0 bps) means Sberbank is already #1 for that period; the tallest bars show where becoming #1 would need the biggest increase.',
  },
  simrank: {
    title: 'Sberbank rank today and after the change',
    what: "Sberbank's rank at every period today, and after the rate change you set with the slider.",
    how: "Rank 1 = the highest rate. Rank = 1 + the number of other banks paying more. The new rate is today's rate plus the slider change.",
    filters: 'Deposit amount, the slider, deposit type, banks to compare and "Include rates from".',
    read: 'Where the "after change" line sits higher than "today", the change wins positions.',
  },
  simcost: {
    title: 'Extra interest cost vs cost to be #1',
    what: 'The extra interest Sberbank would pay per deposit for the change you set, next to what it would cost to match the best other bank.',
    how: 'Cost in ₹ lakh = deposit amount (₹ Cr) × basis points × days ÷ 36,500 (simple interest over the full period), for a typical deposit in the selected range.',
    filters: 'Deposit amount, the slider, deposit type, banks to compare and "Include rates from".',
    read: 'Where the bar is below the line, the change costs less than becoming #1 would.',
  },
}

export function HelpButton({ id }) {
  const [open, setOpen] = useState(false)
  const h = HELP[id]
  if (!h) return null
  return (
    <>
      <button className="btn sm icon-only help-btn" onClick={() => setOpen(true)} title="What does this chart show?" aria-label={`Help: ${h.title}`}><Icon name="help" size={16} /></button>
      {open && (
        <Modal title={h.title} onClose={() => setOpen(false)} actions={<button className="btn primary" onClick={() => setOpen(false)}>Got it</button>}>
          <dl className="help-list">
            <dt><Icon name="eye" size={15} />What it shows</dt><dd>{h.what}</dd>
            <dt><Icon name="calc" size={15} />How it is calculated</dt><dd>{h.how}</dd>
            <dt><Icon name="filter" size={15} />Filters that apply</dt><dd>{h.filters}</dd>
            <dt><Icon name="target" size={15} />How to read it</dt><dd>{h.read}</dd>
          </dl>
          <p className="help-tip"><Icon name="info" size={14} />Hover for exact values · drag to zoom, double-click to reset · toolbar: zoom in / out / reset · <b>Download</b>: PNG, SVG or interactive HTML (keeps hover, zoom and drill-down, works offline)</p>
        </Modal>)}
    </>
  )
}
