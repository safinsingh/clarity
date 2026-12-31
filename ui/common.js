export const $ = (id) => document.getElementById(id)
export const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
export const clamp = (n, lo, hi) => Math.max(lo, Math.min(n, hi))
export function clock(sec) {
  const t = Math.floor(Math.max(0, sec || 0)),
    hours = Math.floor(t / 3600)
  const pad = (n) => String(n).padStart(2, '0')
  return (hours ? hours + ':' + pad(Math.floor(t / 60) % 60) : Math.floor(t / 60)) + ':' + pad(t % 60)
}
export function lastBefore(list, t, field = 'start') {
  let lo = 0,
    hi = list.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (list[mid][field] <= t) lo = mid + 1
    else hi = mid
  }
  return list[lo - 1]
}
export async function api(path, body, opts = {}) {
  const resp = await fetch('/api/' + path, {
    headers: { 'X-Clarity': '1', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    ...(body ? { method: 'POST', body: JSON.stringify(body) } : {}),
    ...opts,
  })
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}))
    throw Error(data.error || 'This request could not be completed. Try again.')
  }
  return resp
}
export async function get(path, body) {
  return (await api(path, body)).json()
}
export function pref(key, otherwise) {
  try {
    return JSON.parse(localStorage.getItem('clarity.' + key)) ?? otherwise
  } catch {
    return otherwise
  }
}
export function remember(key, value) {
  try {
    localStorage.setItem('clarity.' + key, JSON.stringify(value))
  } catch {}
}
export const base = (d) => 'lectures/' + d.id
export const stream = (d, track) =>
  '/api/' + base(d) + '/media/' + (track === 'original' ? 'original' : d.selected)
let message
export function toast(s) {
  clearTimeout(message)
  $('toast').textContent = s
  $('toast').hidden = false
  message = setTimeout(() => ($('toast').hidden = true), 3200)
}
export const reasons = {
  scene: 'The explanation was rebuilt across short breaths on the same slide.',
  interaction: 'Audience exchanges and the lecturer’s original question format are protected.',
  restart: 'A false start obscured the thought.',
  syntax: 'The sentence was rephrased to make the relationship easier to hear.',
  windup: 'The lead-in was shortened to bring out the point.',
  connection: 'An implied connection was stated aloud.',
  unclear: 'A name, term or technical detail was uncertain.',
  meaning: 'The alternative could have changed the meaning.',
  number: 'A quantity could have changed.',
  timing: 'A natural reading didn’t fit the available time.',
  dense: 'The alternative was too compressed for listening.',
  boundary: 'There was no quiet place to switch voices.',
  overlap: 'Two voices or word timings overlapped.',
  slide: 'A slide changed during this phrase.',
  speaker: 'This is an audience exchange.',
  event: 'This is part of the room sound.',
  tight: 'There was too little space between words.',
  fragment: 'This phrase depends on the surrounding speech.',
  format: 'The proposed wording did not pass the speech checks.',
  unavailable: 'A speech service was unavailable.',
  depth: 'A light edit would have required changing too many words.',
  delivery: 'The new wording was still awkward to follow aloud.',
}
export const flagged = (r) =>
  r?.status === 'protected' && ['unclear', 'meaning', 'number', 'unavailable'].includes(r.reason)
