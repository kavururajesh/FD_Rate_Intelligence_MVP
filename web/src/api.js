import { setPeriodBands } from './util.js'
/* Calls to the local server. Every call sends the selected dataset (Raw or Live). */
async function call(url, opts) {
  let r
  try { r = await fetch(url, opts) } catch { throw new Error('Cannot reach the local server. Is the application still running?') }
  if (!r.ok) {
    let msg = r.statusText
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : msg } catch { /* ignore */ }
    const e = new Error(msg); e.status = r.status
    throw e
  }
  return r.json()
}
const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&')
const post = (url, body) => call(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })

/** Every call carries the global Raw / Live choice (mode), so all screens and AI answers use the same data set. */
export const api = {
  meta: (mode) => call('/api/meta?' + qs({ mode })),
  mOptions: (mode, date) => call('/api/market/options?' + qs({ mode, date })).then((o) => { setPeriodBands(o?.tenors); return o }),
  m: (name, p) => call(`/api/market/${name}?` + qs(p)),
  mAsk: (b) => post('/api/market/ask', b),
  chat: (question, mode, date) => post('/api/chat', { question, mode, date: date || undefined }),
  chatReset: () => call('/api/chat', { method: 'DELETE' }),
  linkCheck: () => post('/api/links/check'),                 // optional add-on (LINK_CHECK)
}
