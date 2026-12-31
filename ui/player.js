import {
  $,
  clamp,
  clock,
  lastBefore,
  pref,
  remember,
  stream,
  toast,
  flagged,
  reasons,
} from './common.js'
import { icon } from './icons.js'
import { safeSkipPoints, crossedSkip, mixRate } from './timing.js'

const videos = { original: $('original'), mix: $('mix') }
const surface = $('media'),
  rail = $('rail'),
  canvas = $('wave'),
  ctx = canvas.getContext('2d')
let lecture = null,
  active = videos.original,
  preferred = 'mix',
  replay = null,
  caps = pref('captions', false)
let changes = [],
  current = null,
  lastSave = -1,
  anim = 0,
  enabled = true,
  revision = 0
let vol = clamp(+pref('volume', 0.85), 0, 1),
  mute = pref('muted', false)
export const voiceRates = [0.8, 0.9, 0.95, 1, 1.05, 1.1, 1.15, 1.2, 1.25, 1.5]
export let voiceSpeed = Number(pref('voiceSpeed', 1))
if (!voiceRates.includes(voiceSpeed)) voiceSpeed = 1
let speed = +pref('speed', 1)
export function applySpeed(media, generated = false) {
  const rate = generated ? speed * voiceSpeed : speed
  media.defaultPlaybackRate = rate
  media.playbackRate = rate
}
function syncMixRate() {
  if (!lecture || !isMix()) return
  const t = time()
  const rate = mixRate(speed, voiceSpeed, lastBefore(changes, t), t)
  if (Math.abs(active.playbackRate - rate) > 0.0001) active.playbackRate = rate
}
let skipping = pref('skipToVisual', false),
  skips = [],
  previousTime = null,
  previewEnd = null
const skip = $('skip-visual')
skip.checked = skipping
skip.onchange = () => {
  skipping = skip.checked
  previousTime = null
  remember('skipToVisual', skipping)
  if (skipping)
    toast(
      skips.length
        ? 'After a shorter reading, skip to the next visual change if no one speaks in between.'
        : 'Auto-skip is on. No safe gaps in this mix.',
    )
}
const ui = { mode: () => {}, tick: () => {}, compare: () => {}, follow: () => {} }
export const onPlayer = (hooks) => Object.assign(ui, hooks)
export const time = () => active.currentTime || 0
export const playing = () => !active.paused
export const isMix = () => active === videos.mix
export const getCurrent = () => current
export function pause() {
  active.pause()
  previewEnd = null
  previousTime = null
}
export function previewRange(start, end) {
  pause()
  seek(start, false)
  previewEnd = end
  play()
}
export function closePlayer() {
  if (!lecture) return
  save(true)
  revision++
  lecture = null
  previousTime = previewEnd = null
  replay = current = null
  cancelAnimationFrame(anim)
  for (const v of Object.values(videos)) {
    v.pause()
    v.removeAttribute('src')
    v.removeAttribute('poster')
    v.load()
  }
}
export function openPlayer(data, position = 0, track = pref('track', 'mix')) {
  closePlayer()
  lecture = data
  revision++
  changes = data.rows.filter((r) => r.status === 'changed')
  skips = safeSkipPoints(data)
  $('skip-control').hidden = !data.video
  $('skip-control').title =
    'After shorter narration, jump to the next visual change only if there’s no intervening speech. ' +
    skips.length +
    ' eligible ' +
    (skips.length === 1 ? 'gap' : 'gaps') +
    ' in this mix.'
  enabled = Boolean(data.selected && changes.length)
  preferred = enabled && track === 'mix' ? 'mix' : 'original'
  active = videos[preferred]
  $('track-mix').disabled = !enabled
  $('next').disabled = !enabled
  $('replay').disabled = !data.rows.length
  $('scrub').max = data.duration
  $('duration').textContent = clock(data.duration)
  $('speed').value = String(speed).replace(/^0\./, '.')
  if (!$('speed').value) {
    speed = 1
    $('speed').value = '1'
  }
  $('audio-view').hidden = data.video
  const poster = data.views.find((v) => v.stop - v.start > 5) || data.views[0]
  for (const [which, v] of Object.entries(videos)) {
    if (which === 'mix' && !enabled) continue
    v.preload = which === preferred ? 'auto' : 'metadata'
    if (poster) v.poster = `/api/lectures/${data.id}/frames/${poster.id}.jpg`
    v.src = stream(data, which)
    applySpeed(v)
  }
  lastSave = -1
  activate(preferred, clamp(position, 0, Math.max(0, data.duration - 0.05)), false)
  draw()
}
function save(force = false) {
  if (!lecture || replay || !active.readyState) return
  const t = time()
  if (force || Math.abs(t - lastSave) >= 2.5) {
    remember('pos.' + lecture.id, t >= lecture.duration - 1 ? 0 : t)
    lastSave = t
  }
}
function volume() {
  $('volume').value = mute ? 0 : vol
  for (const v of Object.values(videos)) {
    v.volume = vol
    v.muted = mute || v !== active
  }
  $('mute').innerHTML = icon(mute || !vol ? 'muted' : 'sound')
  $('mute').setAttribute('aria-label', mute || !vol ? 'Unmute' : 'Mute')
}
function mode() {
  ui.mode(isMix())
  for (const [key, v] of Object.entries(videos)) {
    const yes = v === active
    v.classList.toggle('active', yes)
    $('track-' + key).setAttribute('aria-pressed', yes)
  }
  $('mode-note').hidden = !replay
  $('mode-note').innerHTML = replay ? icon('repeat') + 'Replaying original' : ''
  $('replay').classList.toggle('running', !!replay)
  $('replay').querySelector('span').textContent = replay ? 'Return to lecture' : 'Replay original'
  $('replay').setAttribute('aria-label', replay ? 'Return to lecture' : 'Replay original')
  $('next').setAttribute('aria-label', 'Next change')
  volume()
  controls()
}
function controls() {
  const p = playing()
  $('play').innerHTML = icon(p ? 'pause' : 'play')
  $('play').setAttribute('aria-label', p ? 'Pause' : 'Play')
  $('screen').innerHTML = '<span>' + icon(p ? 'pause' : 'play') + '</span>'
  $('captions').setAttribute('aria-pressed', caps)
}
async function play() {
  if (!lecture) return
  const v = active,
    request = revision
  syncMixRate()
  try {
    await v.play()
    if (v !== active) v.pause()
  } catch (err) {
    if (request !== revision || err.name === 'AbortError') return
    if (v === videos.mix && err.name === 'NotSupportedError') fallback()
    else toast('Press play to continue.')
  }
}
function activate(key, at, resume) {
  previousTime = previewEnd = null
  const next = videos[key]
  revision++
  if (active !== next) {
    active.pause()
    active = next
  }
  active.currentTime = clamp(at, 0, lecture.duration)
  active.playbackRate = speed
  if (!resume) active.pause()
  mode()
  current = null
  tick(true)
  if (resume) play()
}
function fallback() {
  if (!lecture || !enabled) return
  const t = time(),
    resume = playing()
  enabled = false
  preferred = 'original'
  replay = null
  $('track-mix').disabled = $('next').disabled = true
  activate('original', t, resume)
  toast('The alternate track is unavailable. Playing the original.')
}
export function toggle() {
  if (!lecture) return
  if (playing()) pause()
  else {
    if (active.ended) seek(0, false)
    play()
  }
}
export function choose(key) {
  if (!lecture || (key === 'mix' && !enabled)) return
  const t = time(),
    resume = playing()
  replay = null
  preferred = key
  remember('track', key)
  activate(key, t, resume)
}
export function seek(t, resume = playing()) {
  if (!lecture) return
  previewEnd = previousTime = null
  t = clamp(t, 0, lecture.duration)
  if (replay) {
    replay = null
    activate(preferred, t, resume)
  } else {
    if (!resume) pause()
    active.currentTime = t
    if (resume && active.paused) play()
    tick(true)
  }
  save(true)
}
export function jumpTo(t, resume = true) {
  ui.follow()
  seek(t, resume)
}
function nextChange() {
  if (!enabled) return
  const item = changes.find((c) => c.start > time() + 0.08) || changes[0]
  if (!item) return
  if (preferred !== 'mix') choose('mix')
  jumpTo(item.start)
}
function replayOriginal(row) {
  if (!lecture?.rows.length) return
  if (replay && !row) {
    finishReplay(false)
    return
  }
  const timeline = lecture.rows
  let r = row || lastBefore(timeline, time() + 0.01) || timeline[0]
  const originalAt = replay?.at ?? time(),
    was = replay?.playing ?? playing()
  let start = r.start,
    end = r.end
  // A speaker can pause halfway through a sentence. Include preceding fragments for a useful replay.
  if (!row && r.status !== 'changed' && r.reason !== 'speaker') {
    let n = r.id
    while (
      n > 0 &&
      end - timeline[n - 1].start <= 17 &&
      timeline[n].start - timeline[n - 1].end < 1.4 &&
      !/[.!?]["”]?$/.test(timeline[n - 1].original) &&
      !['speaker', 'event'].includes(timeline[n - 1].reason)
    ) {
      n--
      start = timeline[n].start
    }
  }
  replay = { at: originalAt, end, playing: was, specific: !!row }
  ui.follow()
  activate('original', Math.max(0, start - 0.045), true)
}
function finishReplay(completed) {
  if (!replay) return
  const previous = replay
  replay = null
  const target =
    completed && previous.playing && !previous.specific
      ? Math.max(previous.at, previous.end)
      : previous.at
  activate(preferred, target, previous.playing)
}
function caption(t, r) {
  if (!caps || !r || t < r.start || t >= r.end) {
    $('subtitles').hidden = true
    return
  }
  const changed = isMix() && r.status === 'changed'
  let text
  const list = changed ? r.spokenCues : r.cues
  if (list?.length) {
    const cue = lastBefore(list, t)
    text = cue && t < cue.end ? cue.text : ''
  } else {
    const words = (changed ? r.text : r.original).split(/\s+/)
    const n = Math.ceil(words.length / 10)
    const d = changed ? r.audio.spoken : r.end - r.start
    const index = Math.floor(((t - r.start) * n) / d)
    text = words
      .slice(Math.round((index * words.length) / n), Math.round(((index + 1) * words.length) / n))
      .join(' ')
  }
  $('subtitles').hidden = !text
  if ($('subtitles').textContent !== text) $('subtitles').textContent = text
}
function describe(r) {
  const now = $('now-text')
  if (replay) now.innerHTML = icon('repeat') + ' Original audio · Returns automatically'
  else if (isMix() && r?.status === 'changed')
    now.innerHTML = `<span class="active">${icon('wave')}Clarity</span> ${reasons[r.reason] || 'Rephrased for listening.'}`
  else if (flagged(r)) now.innerHTML = `${icon('shield')} Original kept · ${reasons[r.reason]}`
  else if (!isMix() && enabled) now.innerHTML = icon('mic') + ' Listening to the original recording'
  else if (
    lecture.summary?.settings.stop &&
    (time() < lecture.summary.settings.start || time() >= lecture.summary.settings.stop)
  )
    now.innerHTML = icon('mic') + ' Original audio · Outside the sample'
  else if (enabled) now.innerHTML = '<span class="cue"></span>Green marks show where Clarity steps in.'
  else now.textContent = lecture.selected ? 'Original audio throughout this mix.' : 'Original recording'
  $('compare').hidden = !r || !(r.status === 'changed' || flagged(r))
}
function tick(force = false) {
  if (!lecture) return
  const t = time()
  if (previewEnd != null && t >= previewEnd && !active.seeking) {
    seek(previewEnd, false)
    return
  }
  if (
    skipping &&
    isMix() &&
    playing() &&
    !active.seeking &&
    !replay &&
    previewEnd == null &&
    $('range-editor').hidden
  ) {
    const point = force ? null : crossedSkip(skips, previousTime, t)
    previousTime = t
    if (point) {
      seek(point.to, true)
      toast('Skipped ' + (point.to - point.start).toFixed(1) + 's to the next visual change')
      return
    }
  } else previousTime = null
  if (replay && t >= replay.end - 0.005 && !active.seeking) {
    finishReplay(true)
    return
  }
  const r = lastBefore(lecture.rows, t)
  syncMixRate()
  $('time').textContent = clock(t)
  $('scrub').value = t
  $('scrub').setAttribute('aria-valuetext', clock(t) + ' of ' + clock(lecture.duration))
  caption(t, r)
  const changed = r !== current
  current = r
  const statusTime = r && t < r.end
  if (changed || force || $('now').dataset.speaking !== String(!!statusTime)) {
    $('now').dataset.speaking = String(!!statusTime)
    describe(statusTime ? r : null)
  }
  ui.tick(t, r, force || changed)
  draw()
  save()
}
let lastPaint = 0
function loop(t) {
  if (!lecture || active.paused) return
  if (t - lastPaint > 45 || replay) {
    lastPaint = t
    tick()
  } else if (voiceSpeed !== 1) syncMixRate()
  if (!active.paused) anim = requestAnimationFrame(loop)
}
let bg = null
function draw(resize = false) {
  if (!lecture) return
  const rect = rail.getBoundingClientRect(),
    w = Math.round(rect.width),
    h = Math.round(rect.height)
  if (w < 1 || h < 1) return
  const scale = Math.min(3, window.devicePixelRatio || 1)
  if (resize || canvas.width !== Math.floor(w * scale) || !bg || bg.data !== lecture) {
    canvas.width = Math.floor(w * scale)
    canvas.height = Math.floor(h * scale)
    ctx.setTransform(scale, 0, 0, scale, 0, 0)
    const bars = new Path2D(),
      marks = new Path2D()
    const values = lecture.wave || [],
      nbars = Math.floor(w / 3.3)
    const boundaries = changes.map((c) => [
      (w * c.start) / lecture.duration,
      Math.max(3, (w * (c.end - c.start)) / lecture.duration),
    ])
    for (let i = 0; i < nbars; i++) {
      const x = (i * w) / nbars
      const range = values.slice(
        Math.floor((i * values.length) / nbars),
        Math.ceil(((i + 1) * values.length) / nbars),
      )
      const level = values.length
        ? Math.max(0, ...range) * 0.006 + (range.reduce((sum, n) => sum + n, 0) * 0.004) / range.length
        : 0.15
      const size = Math.max(2, level * (h - 8))
      bars.rect(x, (h - size) / 2, 1.85, size)
    }
    for (let [x, len] of boundaries) marks.rect(x, 2, len, h - 4)
    bg = { bars, marks, data: lecture }
  }
  const x = (w * time()) / lecture.duration
  ctx.clearRect(0, 0, w, h)
  ctx.fillStyle = '#53625b'
  ctx.fill(bg.bars)
  ctx.save()
  ctx.beginPath()
  ctx.rect(0, 0, x, h)
  ctx.clip()
  ctx.fillStyle = '#d2dbd5'
  ctx.fill(bg.bars)
  ctx.restore()
  ctx.fillStyle = '#78daa9'
  ctx.fill(bg.marks)
  ctx.fillStyle = '#fff'
  ctx.fillRect(Math.min(w - 2, Math.max(0, x - 1)), 0, 2, h)
}
new ResizeObserver(() => draw(true)).observe(rail)
for (const v of Object.values(videos)) {
  v.addEventListener('play', () => {
    if (v !== active) {
      v.pause()
      return
    }
    controls()
    cancelAnimationFrame(anim)
    anim = requestAnimationFrame(loop)
  })
  v.addEventListener('pause', () => {
    if (v === active) {
      controls()
      save(true)
    }
  })
  v.addEventListener('timeupdate', () => {
    if (v === active) tick()
  })
  v.addEventListener('seeked', () => {
    if (v === active) tick(true)
  })
  v.addEventListener('loadedmetadata', () => {
    v.playbackRate = speed
    if (v === active) tick(true)
  })
  v.addEventListener('ended', () => {
    if (v === active && replay) finishReplay(true)
  })
  v.addEventListener('error', () => {
    if (!lecture || !v.hasAttribute('src')) return
    if (v === videos.mix) fallback()
    else toast('Couldn’t read the original recording.')
  })
}
$('track-original').onclick = () => choose('original')
$('track-mix').onclick = () => choose('mix')
$('play').onclick = $('screen').onclick = toggle
$('back').onclick = () => seek(time() - 10)
$('forward').onclick = () => seek(time() + 10)
$('next').onclick = nextChange
$('replay').onclick = () => replayOriginal()
$('compare').onclick = () => ui.compare(current)
$('scrub').oninput = (e) => {
  ui.follow()
  seek(Number(e.target.value))
}
$('scrub').onpointermove = (e) => {
  if (!lecture) return
  const rect = rail.getBoundingClientRect(),
    x = e.clientX - rect.left,
    t = clamp(x / rect.width, 0, 1) * lecture.duration
  const item = changes.find((c) => c.start <= t && t <= c.end)
  const tip = $('tip')
  tip.textContent = clock(t) + (item ? ' · Clarity' : '')
  tip.style.left = clamp(x, 55, rect.width - 55) + 'px'
  tip.hidden = false
}
$('scrub').onpointerleave = () => {
  $('tip').hidden = true
}
$('volume').oninput = (e) => {
  vol = +e.target.value
  mute = false
  volume()
  remember('volume', vol)
  remember('muted', false)
}
$('mute').onclick = () => {
  if (vol === 0) {
    vol = 0.7
    mute = false
    remember('volume', vol)
  } else mute = !mute
  volume()
  remember('muted', mute)
}
export function setVoiceSpeed(rate) {
  if (!voiceRates.includes(rate)) return
  voiceSpeed = rate
  remember('voiceSpeed', rate)
  syncMixRate()
  ui.speedChanged?.()
}
$('speed').onchange = () => {
  speed = Number($('speed').value)
  remember('speed', speed)
  for (const video of Object.values(videos)) applySpeed(video)
  syncMixRate()
  ui.speedChanged?.()
}
$('captions').onclick = () => {
  caps = !caps
  remember('captions', caps)
  controls()
  tick(true)
}
$('fullscreen').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await $('player-wrap').requestFullscreen()
  } catch {
    toast('Full screen is not available in this browser.')
  }
}
document.addEventListener(
  'fullscreenchange',
  () => ($('fullscreen').innerHTML = icon(document.fullscreenElement ? 'shrink' : 'expand')),
)
window.addEventListener('pagehide', () => save(true))
export { replayOriginal, nextChange }
