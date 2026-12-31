import { clock } from './common.js'

export function precise(sec) {
  const ms = Math.round(sec * 1000)
  const fraction = String(ms % 1000)
    .padStart(3, '0')
    .replace(/0+$/, '')
  return clock(Math.floor(ms / 1000)) + (fraction ? '.' + fraction : '')
}

export function parseTime(value) {
  const parts = value.trim().split(':')
  if (parts.length > 3 || !/^\d+(?:\.\d{1,3})?$/.test(parts.at(-1))) return NaN
  if (parts.slice(0, -1).some((p) => !/^\d+$/.test(p)) || parts.slice(1).some((p) => +p >= 60))
    return NaN
  return Math.round(parts.reduce((t, n) => t * 60 + Number(n), 0) * 1000) / 1000
}

export function union(ranges) {
  const result = []
  for (const [a, b] of [...ranges].sort((x, y) => x[0] - y[0])) {
    if (result.length && a <= result.at(-1)[1]) result.at(-1)[1] = Math.max(b, result.at(-1)[1])
    else result.push([a, b])
  }
  return result
}

export function snap(rows, [a, b]) {
  const inside = rows.filter((r) => a < r.end && r.start < b)
  return inside.length ? [inside[0].start, inside.at(-1).end] : [a, b]
}

export function wholeSlide(lecture, time) {
  const slide = lecture.views?.find((v) => v.start <= time && time < v.stop)
  return !slide ? null : [slide.start, Math.min(slide.stop, lecture.duration)]
}

export function previewEdit(rows, time) {
  const edited = rows.filter((r) => r.status === 'changed')
  return edited.find((r) => r.end > time) ?? edited.at(-1)
}

// All visible timecodes stay in lecture seconds. The second coordinate follows the muxed media.
export function remap(points, t, inverse = false) {
  if (!points?.length) return t
  const from = inverse ? 1 : 0,
    to = 1 - from
  let low = 0,
    high = points.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if (points[mid][from] <= t) low = mid + 1
    else high = mid
  }
  if (!low) return t
  const a = points[low - 1]
  if (low % 2 === 0) return a[to] + (t - a[from])
  const b = points[low]
  return a[to] + ((t - a[from]) * (b[to] - a[to])) / (b[from] - a[from])
}

export function mixRate(base, row, time) {
  if (row?.status !== 'changed' || time < row.start || time >= (row.speechEnd ?? row.end)) return base
  return base * (row.legacyRate ?? 1)
}

export function safeSkipPoints({ rows, cuts, video, duration }) {
  if (!video || !cuts?.length) return []
  const points = []
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i]
    if (row.status !== 'changed' || !(row.audio?.spoken > 0)) continue
    const end = row.speechEnd ?? row.start + row.audio.spoken
    if (row.end - end < 0.2) continue
    // Keep a question's original room for a response, even when skip is on.
    if (/\?[”"’']?\s*$/.test(row.text || row.original || '')) continue
    const next = cuts.find((c) => c.time > row.start)
    const limit = rows[i + 1]?.start ?? duration
    // Never skip even an unvoiced transcript event, the start of another
    // sentence or a transition that has already begun.
    if (!next || next.time < row.end || next.time > limit - 0.03 || next.time - end < 0.65) continue
    points.push({ start: end + 0.16, to: next.time, id: row.id })
  }
  return points
}

export function crossedSkip(points, before, t) {
  if (before == null || t <= before || t - before > 1.25) return null
  return points.find((p) => before < p.start && p.start <= t && t < p.to - 0.08) ?? null
}

export function frequencyLabel(n) {
  if (!n) return 'Original only'
  return n < 30
    ? 'Rare'
    : n < 45
      ? 'Selective'
      : n < 65
        ? 'Balanced'
        : n < 85
          ? 'Frequent'
          : 'Every safe thought'
}
export function depthLabel(n) {
  return n <= 15
    ? 'Minimal'
    : n < 40
      ? 'Light'
      : n < 65
        ? 'Natural'
        : n < 85
          ? 'Scene rewrite'
          : 'Deep scene rewrite'
}
export const defaults = { frequency: 30, depth: 50, manual: false, expressive: false }
export function matchesMix(v, settings) {
  const s = v.settings
  if (s.parent || v.warnings || !s.expressive || s.explicit) return false
  if (!settings.manual && settings.frequency && (v.terminologyRevision !== 1 || v.paceRevision !== 1))
    return false
  if (!settings.manual && settings.frequency && settings.depth >= 65 && v.sceneRevision !== 1)
    return false
  const { voice_cues = {}, style_notes = '', model_config_id = '', ...rest } = settings
  if (
    !settings.manual &&
    settings.frequency &&
    (s.adaptive_terms || (s.model_config_id || '') !== model_config_id)
  )
    return false
  const saved = s.voice_cues || {}
  return (
    (s.style_notes || '') === style_notes &&
    Object.keys(voice_cues).length === Object.keys(saved).length &&
    Object.entries(voice_cues).every(([k, cue]) => saved[k] === cue) &&
    Object.entries(rest).every(([k, value]) => (s[k] ?? defaults[k]) === value)
  )
}

export function resolveNote(note, rows) {
  const readings = rows.filter(
    (r) => r.status === 'changed' && r.start >= note.start && r.end <= note.end,
  )
  let heading = note.heading,
    explanation = note.explanation
  if (note.status !== 'clear') {
    if (readings.length) {
      heading = 'Clarified wording'
      explanation = readings.map((r) => r.text).join(' ')
    } else {
      heading = 'Original kept'
      explanation =
        'There wasn’t enough clear speech to explain this safely. Try including the surrounding sentence.'
    }
  }
  return { ...note, heading, explanation, changes: readings.length }
}

export function watchRoute(hash) {
  const match = hash.match(/^#watch\/([\w-]+)(?:\?(.*))?$/)
  if (!match) return null
  const params = new URLSearchParams(match[2] || '')
  const at = params.get('at'),
    mix = params.get('mix'),
    track = params.get('track')
  return {
    code: match[1],
    ...(track === 'original' || track === 'mix' ? { track } : {}),
    at: at && /^\d+(\.\d+)?$/.test(at) && Number.isFinite(+at) ? +at : null,
    version: mix && /^[a-f0-9]{16}$/.test(mix) ? mix : '',
  }
}
