/* Plotly chart: bank colours, hover, zoom, click-to-drill and downloads (PNG, SVG, interactive HTML). */
import { useEffect, useRef, useState } from 'react'
import plotlyUrl from 'plotly.js-cartesian-dist-min/plotly-cartesian.min.js?url'
import Icon from './Icon.jsx'

let plotlyPromise
const loadPlotly = () => (plotlyPromise ||= import('plotly.js-cartesian-dist-min').then((m) => m.default || m))

const PEERS = ['#2563EB', '#F97316', '#8B5CF6', '#EC4899', '#0EA5E9', '#EAB308', '#6366F1', '#EF4444', '#0891B2', '#A855F7', '#F43F5E', '#D97706', '#64748B', '#7C3AED', '#DB2777']
// one fixed colour per bank in every chart (lines, bars, rate ladder); Sberbank is always the brand green
const BANKS = ['HDFC', 'ICICI', 'SBI', 'RBL', 'IDFC FIRST', 'Axis', 'Kotak Mahindra', 'Bank of Baroda', 'Canara', 'PNB', 'IndusInd', 'AU SFB', 'HSBC', 'Punjab & Sind', 'Bank of Maharashtra']
const bankColor = (name) => {
  const n = String(name || '')
  const k = BANKS.filter((b) => n === b || n.startsWith(b + ' ')).sort((a, b) => b.length - a.length)[0]
  return k ? PEERS[BANKS.indexOf(k) % PEERS.length] : null
}
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()

function build(spec, c) {
  const traces = []
  let layout = {}
  let height = 380
  const sber = (n) => n === spec.highlight || n === 'Sberbank corporate'
  const isPct = spec.unit === '%'
  const hoverFmt = isPct ? '%{y:.2f}%' : '%{y:.2f}'
  const num = (v) => (v == null ? '' : isPct ? `${v.toFixed(2)}%` : `${+v.toFixed(2)}${spec.unit ? ' ' + spec.unit : ''}`)
  const styleOf = (n, i) => /median/i.test(n) ? { color: '#64748B', dash: 'dash', w: 2.4 } : /best (peer|other)/i.test(n) ? { color: '#F59E0B', dash: 'solid', w: 2.4 } : /lowest/i.test(n) ? { color: '#9AA7A0', dash: 'dot', w: 2 } : /current|today/i.test(n) ? { color: '#94A3B8', dash: 'dot', w: 2.4 } : /projected|after change/i.test(n) ? { color: c.brand, dash: 'solid', w: 4 } : null
  const isRank = /^rank/i.test(spec.y_title || '')
  // deposit sizes (12 standard slabs): smallest red (the weak spot), then light to dark green
  const SIZE = ['#E0605E', '#CDEDD7', '#B6E3C4', '#9ED9B0', '#86CE9C', '#6DC287', '#56B574', '#40A762', '#2F9552', '#218044', '#166A37', '#0E4D24']
  const bySize = /for each deposit size/i.test(spec.title)
  if (spec.kind === 'line') {
    let i = 0
    spec.series.forEach((s, j) => {
      const hl = sber(s.name)
      const st = bySize ? { color: SIZE[j % SIZE.length], dash: 'solid', w: j === 0 || j === spec.series.length - 1 ? 4 : 2.4 } : styleOf(s.name, i)
      traces.push({ type: 'scatter', mode: 'lines+markers', x: spec.x, y: s.values, name: s.name, connectgaps: false,
        line: { color: st ? st.color : hl ? c.brand : bankColor(s.name) || PEERS[i++ % PEERS.length], width: st ? st.w : hl ? 5 : 2.6, dash: st ? st.dash : /\(/.test(s.name) ? 'dot' : 'solid', shape: 'linear' },
        marker: { size: hl ? 9 : 6, line: { color: c.surface, width: 1 } }, hovertemplate: `%{x}: ${hoverFmt}<extra>${s.name}</extra>`, opacity: hl ? 1 : 0.9 })
    })
    layout = { xaxis: { type: 'category', title: { text: spec.x_title, standoff: 10 }, automargin: true, tickangle: spec.x.some((x) => String(x).length > 12) ? -45 : 'auto' }, yaxis: { title: { text: spec.y_title }, ticksuffix: isPct ? '%' : '', rangemode: 'normal', ...(isRank ? { autorange: 'reversed', dtick: 2 } : {}) }, hovermode: spec.series.length > 1 && !isRank ? 'x unified' : 'closest', hoverdistance: -1, legend: { orientation: 'h', x: 0, y: 1.02, yanchor: 'bottom' }, margin: { l: 56, r: 24, t: 56, b: 60 } }   // the legend sits above the lines so it never meets the long, rotated period names; line charts: a tooltip for the nearest period wherever the mouse is (not on bars - it breaks bar clicks)
    height = 420
  } else if (spec.kind === 'bar') {
    const s = spec.series[0]
    traces.push({ type: 'bar', orientation: 'h', x: s.values, y: spec.x, marker: { color: spec.x.map((n) => (sber(n) ? c.brand : bankColor(n) || (/needed|#1/i.test(spec.title) ? '#F59E0B' : c.bar))), line: { width: 0 }, cornerradius: 5 },
      text: s.values.map(num), textposition: 'outside', cliponaxis: false, hovertemplate: `%{y}: ${isPct ? '%{x:.2f}%' : '%{x}' + (spec.unit || '')}<extra></extra>` })
    const vals = s.values.filter((v) => v != null)
    const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals)                // negative values (e.g. gaps in bps) need room left of zero
    const pad = (hi - lo || 1) * 0.16
    layout = { yaxis: { autorange: 'reversed', automargin: true },
      xaxis: { range: [lo < 0 ? lo - pad : 0, hi > 0 ? hi + pad : (lo < 0 ? pad / 2 : 1)], ticksuffix: isPct ? '%' : '', zeroline: lo < 0, zerolinecolor: c.text, zerolinewidth: 1 }, bargap: 0.28 }
    height = Math.max(260, 60 + 38 * spec.x.length)
  } else if (spec.kind === 'bar_group') {                              // the same banks on two days: grey = earlier day, colour = later day
    const same = (n, k) => (spec.series[0].values[k] != null && spec.series[0].values[k] === spec.series[1].values[k])
    spec.series.forEach((s, j) => traces.push({ type: 'bar', x: spec.x, y: s.values, name: s.name,
      marker: { color: j === 0 ? '#B8C2BC' : spec.x.map((n, k) => (sber(n) ? c.brand : same(n, k) ? '#7FA99A' : '#F59E0B')), cornerradius: 4 },
      text: j === 0 ? undefined : s.values.map(num), textposition: 'outside', cliponaxis: false, hovertemplate: `%{x}: %{y:.2f}%<extra>${s.name}</extra>` }))
    const all = spec.series.flatMap((s) => s.values).filter((v) => v != null)
    layout = { barmode: 'group', xaxis: { type: 'category', tickangle: -35, automargin: true }, yaxis: { title: { text: spec.y_title }, ticksuffix: '%', range: [0, Math.max(1, ...all) * 1.15] }, bargap: 0.25, showlegend: true,
      legend: { orientation: 'h', x: 0, y: 1.02, yanchor: 'bottom' }, margin: { l: 56, r: 24, t: 48, b: 60 } }
    height = 420
  } else if (spec.kind === 'bar_size') {
    const s = spec.series[0]
    traces.push({ type: 'bar', x: spec.x, y: s.values, marker: { color: spec.x.map((_, k) => SIZE[k % SIZE.length]), line: { width: 0 }, cornerradius: 6 },
      text: s.values.map(num), textposition: 'outside', cliponaxis: false, textfont: { size: 13 }, hovertemplate: '%{x}: %{y:.2f}%<extra></extra>' })
    const hi = Math.max(1, ...s.values.filter((v) => v != null))
    layout = { xaxis: { type: 'category', title: { text: spec.x_title, standoff: 14 }, tickangle: -35, automargin: true }, yaxis: { title: { text: spec.y_title }, ticksuffix: '%', range: [0, hi * 1.18] }, bargap: 0.3 }
    height = 380
  } else if (spec.kind === 'bar_line') {
    spec.series.forEach((s) => {
      if (s.type === 'bar') traces.push({ type: 'bar', x: spec.x, y: s.values, name: s.name, marker: { color: c.brand, cornerradius: 4 }, text: s.values.map((v) => (v ? num(v) : '')), textposition: 'outside', cliponaxis: false, hovertemplate: `%{x}: ₹%{y:.2f} lakh<extra>${s.name}</extra>` })
      else traces.push({ type: 'scatter', mode: 'lines+markers', x: spec.x, y: s.values, name: s.name, text: s.labels, line: { color: '#F59E0B', width: 3 }, marker: { size: 7 }, hovertemplate: s.labels ? '%{text}: %{y:.2f}%<extra></extra>' : '%{x}: %{y:.2f}<extra></extra>' })
    })
    layout = { xaxis: { type: 'category', title: { text: spec.x_title, standoff: 10 }, automargin: true, tickangle: -45 }, yaxis: { title: { text: spec.y_title }, ticksuffix: isPct ? '%' : '' }, legend: { orientation: 'h', x: 0, y: 1.02, yanchor: 'bottom' }, margin: { l: 56, r: 70, t: 56, b: 60 }, bargap: 0.3 }
  } else if (spec.kind === 'pie') {
    const s = spec.series[0]
    const total = s.values.reduce((a, b) => a + b, 0) || 1
    let k = 1
    const fixed = { 'Joint highest': '#7CC79A', 'Peer higher': '#E5646A', Leader: c.brand, Competitive: '#9AD3AE', Lagging: '#E5646A', 'Not comparable': '#B8C2BC' }
    const colors = spec.x.map((n) => (/^Sberbank/.test(n) ? c.brand : fixed[n] || PEERS[k++ % PEERS.length]))
    traces.push({ type: 'pie', labels: spec.x, values: s.values, hole: 0.58, sort: false, text: s.values.map((v) => (v / total >= 0.05 ? `${Math.round((v / total) * 100)}%` : '')), textinfo: 'text', textposition: 'inside', insidetextorientation: 'horizontal', textfont: { size: 13, color: '#fff' },
      marker: { colors, line: { color: c.surface, width: 2 } },
      hovertemplate: '%{label}: %{value} (%{percent})<extra></extra>' })
    layout = { showlegend: true, legend: { orientation: 'v', x: 1.02, y: 0.5, font: { size: 12 } }, margin: { l: 10, r: 10, t: 10, b: 10 } }
    height = 300
  } else if (spec.kind === 'slabs') {
    // every original slab as a flat step (never averaged); open-ended slabs end at the highest boundary shown, marked "▶ and above"
    const [x0, x1] = spec.x_range
    const xmin = spec.log_x ? 1 : x0                                  // a log axis cannot show 0: amounts below ₹1 Cr start at ₹1 Cr
    let i = 0
    spec.series.forEach((s) => {
      const hl = sber(s.name)
      const color = hl ? c.brand : bankColor(s.name) || PEERS[i++ % PEERS.length]
      const xs = [], ys = [], txt = []
      s.segments.forEach((g, k) => {
        const t = `<b>${s.name}</b><br>${g.rate.toFixed(2)}% · ${g.lo === 0 && !g.open ? `below ₹${g.hi} Cr` : `₹${g.lo}${g.open ? ' Cr and above' : `–${g.hi} Cr`}`}` +
          (g.slabs > 1 ? `<br>${g.slabs} published slabs, same rate` : `<br>as published: ${g.label}`)
        const prev = s.segments[k - 1]
        if (prev && Math.abs(prev.hi - g.lo) > 0.011) { xs.push(null); ys.push(null); txt.push(null) }   // a real gap: no line across it
        xs.push(Math.max(g.lo, xmin), g.hi); ys.push(g.rate, g.rate); txt.push(t, t)                   // back-to-back slabs join with a vertical step
      })
      traces.push({ type: 'scatter', mode: 'lines+markers', x: xs, y: ys, text: txt, name: s.name, connectgaps: false,
        line: { color, width: hl ? 5 : 3 }, marker: { size: hl ? 7 : 5, color }, opacity: hl ? 1 : 0.9, hovertemplate: '%{text}<extra></extra>' })
      const open = s.segments.filter((g) => g.open)
      if (open.length) traces.push({ type: 'scatter', mode: 'markers', x: open.map((g) => g.hi), y: open.map((g) => g.rate), showlegend: false, hoverinfo: 'skip',
        marker: { symbol: 'triangle-right', size: 11, color } })
    })
    const ticks = [1, 2, 3, 5, 10, 25, 50, 100, 250, 500, 1000, 5000].filter((v) => v >= xmin && v <= x1)
    // ticks already say '₹ Cr', so no axis title: with many banks the legend below would overlap it
    layout = { xaxis: { type: spec.log_x ? 'log' : 'linear', tickprefix: '₹', ticksuffix: ' Cr',
      range: spec.log_x ? [Math.log10(xmin), Math.log10(x1)] : [x0, x1], ...(spec.log_x ? { tickvals: ticks } : {}) },
      yaxis: { title: { text: spec.y_title }, ticksuffix: '%' }, hovermode: 'closest', legend: { orientation: 'h', yanchor: 'top', y: -0.12 }, margin: { l: 56, r: 56, t: 30, b: 56 } }
    height = 440
  } else if (spec.kind === 'heatmap') {
    const z = spec.series.map((s) => s.values)
    const m = Math.max(1, ...z.flat().filter((v) => v != null).map(Math.abs))
    const u = spec.unit || 'pp', d = u === 'bps' ? 0 : 2, seq = /needed/i.test(spec.title)
    const na = z.map((r) => r.map((v) => (v == null ? 1 : null)))   // cells with no value: shown as a grey 'N/A' (never an empty-looking gap)
    if (na.flat().some((v) => v != null)) traces.push({ type: 'heatmap', z: na, x: spec.x, y: spec.series.map((s) => s.name), xgap: 2, ygap: 2, showscale: false, hoverinfo: 'skip',
      colorscale: [[0, '#E3E8E5'], [1, '#E3E8E5']], text: na.map((r) => r.map((v) => (v == null ? '' : 'N/A'))), texttemplate: '%{text}', textfont: { size: 11, color: '#6B7A72' } })
    traces.push({ type: 'heatmap', z, x: spec.x, y: spec.series.map((s) => s.name), zmin: seq ? 0 : -m, zmax: m, xgap: 2, ygap: 2,
      text: z.map((r) => r.map((v) => (v == null ? '' : (v > 0 && !seq ? '+' : '') + v.toFixed(d)))), texttemplate: '%{text}', textfont: { size: 12 },
      colorscale: seq ? [[0, c.surface], [0.5, '#FBC58A'], [1, '#E8590C']] : [[0, '#D64545'], [0.25, '#F2A0A0'], [0.5, c.surface], [0.75, '#94D7A8'], [1, '#178A32']], colorbar: { title: { text: u }, thickness: 12, len: 0.8 }, hovertemplate: `%{y}, %{x}: %{z:+.${d}f} ${u}<extra></extra>` })
    layout = { yaxis: { autorange: 'reversed', type: 'category', automargin: true, dtick: 1 }, xaxis: { type: 'category', side: 'bottom', tickangle: -35, automargin: true }, margin: { l: 56, r: 24, t: 20, b: 150 } }   // period names under the grid, clear of the chart toolbar
    height = Math.max(440, 190 + 24 * spec.series.length)          // one readable row per amount bucket
  }
  const base = {
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', autosize: true,
    font: { family: 'Segoe UI, system-ui, sans-serif', size: 13, color: c.text },
    margin: { l: 56, r: 24, t: 30, b: 56 }, hoverlabel: { bgcolor: c.surface, bordercolor: c.brand, font: { family: 'Segoe UI, system-ui, sans-serif', size: 13, color: c.text }, align: 'left' },
    modebar: { bgcolor: 'rgba(0,0,0,0)', color: c.muted || '#8A9690', activecolor: c.brand, orientation: 'h' },
    xaxis: { gridcolor: c.grid, zeroline: false, linecolor: c.grid, ...(layout.xaxis || {}) },
    yaxis: { gridcolor: c.grid, zeroline: false, linecolor: c.grid, ...(layout.yaxis || {}) },
  }
  return { traces, layout: { ...base, ...layout, xaxis: base.xaxis, yaxis: base.yaxis, margin: layout.margin || base.margin }, height }
}

const LIGHT = { brand: '#21A038', text: '#16231C', grid: '#DDE7E1', surface: '#FFFFFF', bar: '#8FA39A', muted: '#5B6B62' }
const CONFIG = { displaylogo: false, responsive: true, displayModeBar: true, scrollZoom: false,
  modeBarButtonsToRemove: ['select2d', 'lasso2d', 'toImage', 'toggleSpikelines', 'hoverClosestCartesian', 'hoverCompareCartesian', 'autoScale2d'] }
const slug = (t) => (t || 'chart').replace(/[^\w]+/g, '_').replace(/^_|_$/g, '').slice(0, 80)
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]))

/** The figure for export: always the light theme, with the chart title on it, so a saved chart is self-explanatory. */
function exportFigure(spec, h) {
  const { traces, layout, height } = build(spec, LIGHT)
  const H = Math.max(h || 0, height, 420)
  return { data: traces, layout: { ...layout, height: H, width: 1300, paper_bgcolor: '#FFFFFF', plot_bgcolor: '#FFFFFF',
    title: { text: `<b>${esc(spec.title)}</b>` + (spec.stamp ? `<br><span style="font-size:12px;color:#5B6B62">${esc(spec.stamp)}</span>` : ''), x: 0.01, xanchor: 'left', font: { size: 18, color: LIGHT.text } }, margin: { ...(layout.margin || {}), t: spec.stamp ? 86 : 70 } } }
}

/* Runs inside the downloaded HTML: click a point -> a drill-down table built from the data embedded in the file (no app or network needed). */
const DRILL_JS = '(' + function (UNIT, EXTRA) {
  var gd = document.getElementById('chart'), box = document.getElementById('drill')
  var e = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c] }) }
  var f = function (v) { if (v == null || isNaN(v)) return '–'; v = +v; return UNIT === '%' ? v.toFixed(2) + '%' : UNIT === 'bps' ? (v > 0 ? '+' : '') + Math.round(v) + ' bps' : (+v.toFixed(2)) + (UNIT ? ' ' + UNIT.trim() : '') }
  var table = function (title, head, rows) {
    return '<h3>' + e(title) + '</h3><table><tr>' + head.map(function (h) { return '<th>' + e(h) + '</th>' }).join('') + '</tr>' +
      rows.map(function (r) { return '<tr>' + r.map(function (c) { return '<td>' + c + '</td>' }).join('') + '</tr>' }).join('') + '</table>'
  }
  gd.on('plotly_click', function (ev) {
    var p = ev.points[0], t = p.data, html = ''
    if (t.type === 'heatmap') {
      var yi = t.y.indexOf(p.y), xi = t.x.indexOf(p.x)
      html = table(p.y + ' at every period', ['Period', 'Value'], t.x.map(function (x, i) { return [e(x), f(t.z[yi][i])] })) +
             table(p.x + ' for every row', ['Row', 'Value'], t.y.map(function (y, j) { return [e(y), f(t.z[j][xi])] }))
    } else if (t.type === 'pie') {
      html = table('All segments', ['Segment', 'Count'], t.labels.map(function (l, i) { return [l === p.label ? '<b>' + e(l) + '</b>' : e(l), e(t.values[i])] }))
    } else if (EXTRA && t.orientation === 'h') {
      var bank = p.y, me = EXTRA.series.filter(function (s) { return s.name === bank })[0], sb = EXTRA.series.filter(function (s) { return s.name === 'Sberbank corporate' })[0]
      if (me && bank !== 'Sberbank corporate') {
        html = table(bank + ' at every period', ['Period', bank, 'Sberbank', 'Sberbank vs ' + bank + ' (bps)'], EXTRA.x.map(function (x, i) {
          var a = me.values[i], b = sb ? sb.values[i] : null
          return [e(x), a == null ? '–' : a.toFixed(2) + '%', b == null ? '–' : b.toFixed(2) + '%', a == null || b == null ? '–' : ((b - a) > 0 ? '+' : '') + Math.round((b - a) * 100)]
        }))
      } else {
        html = table('Rates by bank', ['Bank', 'Rate'], t.y.map(function (n, i) { return [e(n), f(t.x[i])] }))
      }
    } else {
      var hz = t.orientation === 'h', key = hz ? p.y : p.x
      var named = gd.data.filter(function (d) { return d.name && d.showlegend !== false })
      if (named.length > 1) {
        html = table(key + ': every series', ['Series', 'Value'], named.map(function (d) {
          var arr = d.orientation === 'h' ? d.y : d.x, vals = d.orientation === 'h' ? d.x : d.y, i = arr ? arr.indexOf(key) : -1
          return [e(d.name), i < 0 ? '–' : f(vals[i])]
        }))
      } else {
        var arr = hz ? t.y : t.x, vals = hz ? t.x : t.y
        html = table('Selected: ' + key, ['Item', 'Value'], arr.map(function (k, i) { return [k === key ? '<b>' + e(k) + '</b>' : e(k), k === key ? '<b>' + f(vals[i]) + '</b>' : f(vals[i])] }))
      }
    }
    box.innerHTML = html + '<p class="tip">Click another point to drill into it.</p>'
    box.style.display = 'block'
    box.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}.toString() + ')'

let plotlySource
async function exportHtml(spec, h, extra) {
  plotlySource ||= fetch(plotlyUrl).then((r) => r.text())
  const src = await plotlySource
  const fig = exportFigure(spec, h)
  delete fig.layout.width                                              // the saved page fills the browser window
  const json = (o) => JSON.stringify(o).replace(/</g, '\\u003c')
  const facts = (spec.facts || []).map((f) => `<li>${esc(f)}</li>`).join('')
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(spec.title)}</title><style>body{margin:0;background:#F4F7F5;font-family:Segoe UI,system-ui,sans-serif;color:#16231C}
main{max-width:1320px;margin:24px auto;padding:0 16px}.card{background:#fff;border:1px solid #DDE7E1;border-radius:14px;padding:18px 18px 8px;box-shadow:0 2px 10px rgba(14,47,34,.06)}
.brand{color:#21A038;font-weight:700;letter-spacing:.06em;font-size:12px;text-transform:uppercase}.meta{color:#5B6B62;font-size:13px;margin:4px 0 14px}
ul{background:#E8F5EC;border-radius:10px;padding:12px 16px 12px 34px;margin:14px 0 10px;line-height:1.55}.tip{color:#5B6B62;font-size:12.5px;margin:8px 0}#drill{display:none;margin-top:14px}#drill h3{font-size:15px;margin:14px 0 6px}table{border-collapse:collapse;width:100%;max-width:760px;font-size:13.5px}th,td{padding:6px 10px;border-bottom:1px solid #DDE7E1;text-align:left}th{color:#5B6B62;font-size:12px;text-transform:uppercase;letter-spacing:.04em}td+td,th+th{text-align:right}</style>
<script>${src}</script></head><body><main><div class="brand">Sberbank India · Corporate FD Rate Intelligence</div>
<div class="meta">${spec.stamp ? esc(spec.stamp) + ' · ' : ''}Exported ${esc(new Date().toLocaleString())} · hover for exact values, drag to zoom, double-click to reset, click a point to drill down</div>
<div class="card"><div id="chart"></div>${facts ? `<ul>${facts}</ul>` : ''}<div id="drill"></div></div>
<p class="tip">This file works offline - no internet connection or application needed.</p></main>
<script>Plotly.newPlot('chart', ${json(fig.data)}, ${json(fig.layout)}, ${json(CONFIG)});
${DRILL_JS}(${json(spec.unit || '')}, ${json(extra ? { x: extra.x, series: extra.series } : null)})</script></body></html>`
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([html], { type: 'text/html' }))
  a.download = `${slug(spec.title)}.html`
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 4000)
}

/** Download menu: PNG, SVG (both with the title, on a light background) and a self-contained interactive HTML file. */
export function DownloadMenu({ spec, height, drill }) {
  const [open, setOpen] = useState(false)
  const box = useRef(null)
  useEffect(() => {
    if (!open) return
    const off = (e) => { if (box.current && !box.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', off)
    return () => document.removeEventListener('mousedown', off)
  }, [open])
  if (!spec) return null
  const img = (format) => loadPlotly().then((P) => { const f = exportFigure(spec, height); return P.downloadImage(f, { format, filename: slug(spec.title), width: 1300, height: f.layout.height, scale: format === 'png' ? 2 : 1 }) })
  const go = (fn) => { setOpen(false); fn() }
  return (
    <div className="dl" ref={box}>
      <button className="btn sm icon-only" onClick={() => setOpen(!open)} title="Download this chart" aria-label="Download this chart" aria-expanded={open}><Icon name="download" size={16} /></button>
      {open && (
        <div className="dl-menu" role="menu">
          <button role="menuitem" onClick={() => go(() => img('png'))}><Icon name="image" size={15} /><span><b>Image (PNG)</b><small>for slides and email</small></span></button>
          <button role="menuitem" onClick={() => go(() => img('svg'))}><Icon name="image" size={15} /><span><b>Vector image (SVG)</b><small>sharp at any size</small></span></button>
          <button role="menuitem" onClick={() => go(() => exportHtml(spec, height, drill))}><Icon name="chart" size={15} /><span><b>Interactive chart (HTML)</b><small>hover, zoom and drill-down, works offline</small></span></button>
        </div>)}
    </div>
  )
}

export default function Chart({ spec, theme, onPoint, height: forced, title, menu = true }) {
  const ref = useRef(null)
  const [ready, setReady] = useState(false)
  const plotted = useRef(false)

  useEffect(() => {
    let dead = false
    loadPlotly().then((Plotly) => {
      if (dead || !ref.current || !spec) return
      const c = { brand: css('--brand'), text: css('--text'), grid: css('--border'), surface: css('--surface'), bar: css('--chart-bar') || '#8FA39A', muted: css('--muted') }
      const { traces, layout, height } = build(spec, c)
      const h = spec.kind === 'heatmap' ? Math.max(forced || 0, height) : forced || height   // a heatmap never squeezes its rows
      ref.current.style.height = h + 'px'
      Plotly.react(ref.current, traces, { ...layout, height: h }, CONFIG)
      if (!plotted.current) {
        plotted.current = true
        ref.current.on('plotly_click', (ev) => {
          const p = ev.points && ev.points[0]
          if (p && ref.current._onPoint) ref.current._onPoint(spec.kind === 'bar' ? p.y : p.x, p)
        })
      }
      ref.current._onPoint = onPoint
      setReady(true)
    })
    return () => { dead = true }
  }, [spec, theme, forced, onPoint])

  useEffect(() => () => { const el = ref.current; if (el) loadPlotly().then((P) => P.purge(el)) }, [])

  return (
    <div style={{ position: 'relative' }}>
      {!ready && <div className="skeleton" style={{ height: forced || 320, margin: '12px 8px' }} />}
      <div ref={ref} className={`chart ${onPoint ? 'drill' : ''}`} style={{ visibility: ready ? 'visible' : 'hidden', position: ready ? 'static' : 'absolute' }} role="img" aria-label={title || spec?.title} />
      {ready && menu && <div style={{ position: 'absolute', top: 0, left: 6 }}><DownloadMenu spec={spec} height={forced} /></div>}
    </div>
  )
}
