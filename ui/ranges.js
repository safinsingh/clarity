import { $, clamp, clock, toast } from './common.js'
import { icon } from './icons.js'
import * as player from './player.js'
import { precise, parseTime, snap, union, wholeSlide } from './timing.js'

const box = $('range-editor'),
  rail = $('rail'),
  toggle = $('select-range'),
  list = $('rows')
let data = null,
  spans = [],
  active = 0,
  drag = null,
  generate = null,
  beforeOpen = null
export const editing = () => !box.hidden
const inside = (r, [a, b]) => r.start < b && r.end > a
const rounded = (t) => clamp(Math.round(t * 1000) / 1000, 0, data.duration)

export function mount(lecture, callback, prepare) {
  data = lecture
  generate = callback
  beforeOpen = prepare
  toggle.disabled = !data?.selected || !data?.rows.length
  close()
}

function displayError(message = '') {
  $('range-message').textContent = message
  $('range-message').hidden = !message
  $('generate').disabled = Boolean(message)
}

export function markRows() {
  if (!data) return
  const intervals = editing() ? spans : (data.notes || []).map((note) => [note.start, note.end])
  for (const el of list.querySelectorAll('.line:not(.slide):not(.note)')) {
    const row = data.rows[+el.dataset.id]
    el.classList.toggle('highlighted', Boolean(row && intervals.some((range) => inside(row, range))))
  }
}

function paint() {
  const ranges = editing() ? spans : (data?.notes || []).map((note) => [note.start, note.end])
  $('bands').innerHTML = ranges
    .map(
      ([a, b], i) =>
        `<span class="${editing() && i === active ? 'chosen' : ''}" style="left:${(100 * a) / data.duration}%;width:${(100 * (b - a)) / data.duration}%"></span>`,
    )
    .join('')
  markRows()
  if (!editing()) return
  $('range-chips').innerHTML = spans
    .map(
      ([a, b], i) => `<span class="range-chip">
    <button data-span="${i}" aria-pressed="${i === active}" title="Edit highlight ${i + 1}">${precise(a)}–${precise(b)}</button>
    <button data-erase="${i}" aria-label="Remove highlight ${i + 1}">${icon('close')}</button></span>`,
    )
    .join('')
  const [a, b] = spans[active]
  $('whole-slide').hidden = !wholeSlide(data, a)
  $('in-point').value = precise(a)
  $('out-point').value = precise(b)
  displayError(a < b ? '' : 'Set the end after the start.')
}

function show(span) {
  if (!data?.selected || !data.rows.length || document.fullscreenElement) return
  player.pause()
  if (!editing()) {
    beforeOpen?.()
    active = 0
    spans = [span]
    $('watch').classList.add('selecting')
    box.hidden = $('draw-range').hidden = false
    toggle.setAttribute('aria-pressed', 'true')
    $('tip').hidden = true
  } else spans[active] = span
  paint()
}

export function close() {
  drag = null
  spans = []
  active = 0
  $('watch').classList.remove('selecting')
  box.hidden = $('draw-range').hidden = true
  toggle.setAttribute('aria-pressed', 'false')
  $('tip').hidden = true
  paint()
}
function atPlayhead() {
  const t = player.time()
  const row = data.rows.find((r) => r.end > t) || data.rows.at(-1)
  return [row.start, row.end]
}
export function toggleRange() {
  if (editing()) close()
  else if (!toggle.disabled) {
    show(atPlayhead())
    box.scrollIntoView({ block: 'nearest' })
  }
}
toggle.onclick = toggleRange
$('range-close').onclick = close

function fromFields() {
  if (!editing()) return false
  const a = parseTime($('in-point').value),
    b = parseTime($('out-point').value)
  if (!(a >= 0 && a < b && b <= data.duration + 0.001)) {
    displayError('Enter a start and a later end between 0:00 and ' + precise(data.duration) + '.')
    return false
  }
  spans[active] = [a, Math.min(data.duration, b)]
  paint()
  return true
}
for (const id of ['in-point', 'out-point']) {
  const el = $(id)
  el.onchange = fromFields
  el.onkeydown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      if (fromFields()) el.blur()
    }
    if (e.key === 'Escape') {
      paint()
      el.blur()
    }
    if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
      e.preventDefault()
      const t = parseTime(el.value)
      if (Number.isFinite(t)) {
        el.value = precise(rounded(t + (e.key === 'ArrowUp' ? 1 : -1) * (e.shiftKey ? 1 : 0.1)))
        fromFields()
      }
    }
  }
}

$('range-chips').onclick = (e) => {
  const button = e.target.closest('button')
  if (!button) return
  if (button.dataset.erase != null) {
    const i = +button.dataset.erase
    spans.splice(i, 1)
    if (!spans.length) {
      close()
      return
    }
    active = Math.min(active - Number(i < active), spans.length - 1)
  } else active = +button.dataset.span
  paint()
  player.jumpTo(spans[active][0], false)
}

$('range-add').onclick = () => {
  if (!fromFields()) return
  const t = player.time()
  const free = data.rows.filter((r) => !spans.some((s) => inside(r, s)))
  const row = free.find((r) => r.end > t) || free[0]
  if (!row) {
    toast('All phrases are already covered.')
    return
  }
  active = spans.length
  spans.push([row.start, row.end])
  paint()
  $('range-chips').lastElementChild.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  player.jumpTo(row.start, false)
}

export function mark(endpoint) {
  if (toggle.disabled || document.fullscreenElement) return
  const t = rounded(player.time())
  if (!editing()) show(atPlayhead())
  const [a, b] = spans[active]
  if (endpoint === 0) {
    if (t >= data.duration) {
      displayError('Move back before setting the start.')
      return
    }
    spans[active] = [t, t < b ? b : Math.min(data.duration, t + 10)]
  } else {
    if (!t) {
      displayError('Move forward before setting the end.')
      return
    }
    spans[active] = [t > a ? a : Math.max(0, t - 10), t]
  }
  paint()
}
$('at-in').onclick = () => mark(0)
$('at-out').onclick = () => mark(1)
$('snap').onclick = () => {
  if (!fromFields()) return
  spans[active] = snap(data.rows, spans[active])
  paint()
}
$('whole-slide').onclick = () => {
  if (!fromFields()) return
  const span = wholeSlide(data, spans[active][0])
  if (!span) return
  spans[active] = span
  paint()
}
$('hear-range').onclick = () => {
  if (fromFields()) player.previewRange(...spans[active])
}
export function selected() {
  if (!fromFields()) return null
  const ranges = union(spans)
  if (ranges.some(([a, b]) => !data.rows.some((r) => inside(r, [a, b]) && r.reason !== 'event'))) {
    displayError(
      'Each highlight needs to include some speech. Drag across the waveform or choose transcript lines.',
    )
    return null
  }
  return ranges
}
$('generate').onclick = async () => {
  const ranges = selected()
  if (!ranges) return
  player.pause()
  $('generate').disabled = true
  try {
    await generate(ranges)
  } catch (e) {
    displayError(e.message)
    $('generate').disabled = false
  }
}

function pointerTime(e) {
  const r = rail.getBoundingClientRect()
  return rounded(((e.clientX - r.left) / r.width) * data.duration)
}
rail.addEventListener(
  'pointerdown',
  (e) => {
    if (
      e.button !== 0 ||
      toggle.disabled ||
      !data ||
      document.fullscreenElement ||
      (!editing() && !e.shiftKey)
    )
      return
    e.preventDefault()
    e.stopPropagation()
    const t = pointerTime(e),
      initial = editing() ? spans[active] : null
    if (!editing()) show(atPlayhead())
    player.pause()
    rail.setPointerCapture(e.pointerId)
    // A grab near an edge adjusts just that edge. Anywhere else creates a fresh selection.
    const tolerance = (7 * data.duration) / rail.getBoundingClientRect().width
    let anchor = t
    if (initial && Math.min(...initial.map((x) => Math.abs(t - x))) <= tolerance) {
      anchor = Math.abs(t - initial[0]) < Math.abs(t - initial[1]) ? initial[1] : initial[0]
    }
    drag = { x: e.clientX, anchor, moved: false, t, old: spans[active], pointer: e.pointerId }
  },
  true,
)
rail.addEventListener('pointermove', (e) => {
  if (!data || !editing()) return
  const t = pointerTime(e)
  if (drag && drag.pointer === e.pointerId && (drag.moved || Math.abs(e.clientX - drag.x) > 2)) {
    drag.moved = true
    spans[active] = [Math.min(drag.anchor, t), Math.max(drag.anchor, t)]
    paint()
  }
  const rect = rail.getBoundingClientRect()
  $('tip').hidden = false
  $('tip').style.left = clamp(e.clientX - rect.left, 60, rect.width - 60) + 'px'
  $('tip').textContent = drag?.moved ? spans[active].map(precise).join(' – ') : precise(t)
})
function finish(e) {
  if (!drag || drag.pointer !== e.pointerId) return
  const saved = drag
  drag = null
  $('tip').hidden = true
  if (e.type === 'pointercancel' || !saved.moved || spans[active][0] === spans[active][1]) {
    spans[active] = saved.old
    if (e.type !== 'pointercancel') player.jumpTo(saved.t, false)
  } else player.jumpTo(spans[active][0], false)
  paint()
}
rail.addEventListener('pointerup', finish)
rail.addEventListener('pointercancel', finish)
rail.addEventListener('pointerleave', () => {
  if (!drag) $('tip').hidden = true
})

// Native selection works across transcript lines, including a backward drag.
// No text leaves the browser until the listener explicitly requests generation.
function rowOf(node) {
  const el = node?.nodeType === 1 ? node : node?.parentElement
  const line = el?.closest('.line:not(.slide):not(.note)')
  return line && list.contains(line) ? data.rows[+line.dataset.id] : null
}
list.addEventListener('mouseup', (e) => {
  if (!data || toggle.disabled || e.button !== 0 || e.target.closest('button')) return
  const selection = window.getSelection()
  if (!selection || selection.isCollapsed || !selection.toString().trim()) return
  const first = rowOf(selection.anchorNode),
    last = rowOf(selection.focusNode)
  if (!first || !last) return
  show([Math.min(first.start, last.start), Math.max(first.end, last.end)])
})
export function selectRow(r, extend) {
  if (!editing() || !r) return false
  if (extend) {
    const [a, b] = spans[active]
    spans[active] = [Math.min(r.start, a), Math.max(r.end, b)]
  } else spans[active] = [r.start, r.end]
  paint()
  player.seek(r.start, false)
  return true
}
