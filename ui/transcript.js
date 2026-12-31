import { $, esc, lastBefore, clock, flagged, pref, remember } from './common.js'
import { icon } from './icons.js'
import * as player from './player.js'
import { markRows, selectRow } from './ranges.js'
import { precise, resolveNote } from './timing.js'
let d,
  mode = 'all',
  following = true,
  currentNode = null,
  compare = () => {},
  undo = () => {},
  term = ''
const list = $('rows')
const toggle = $('transcript-toggle')
const sidebar = $('sidebar')
function showPanel(open) {
  sidebar.hidden = !open
  $('watch').classList.toggle('panel-closed', !open)
  const text = open ? 'Hide transcript' : 'Show transcript'
  toggle.setAttribute('aria-expanded', open)
  toggle.setAttribute('aria-label', text)
  toggle.title = text + ' (T)'
  if (open && d) requestAnimationFrame(() => update(player.time(), player.getCurrent(), true))
}

export function togglePanel() {
  const open = sidebar.hidden
  remember('transcript', open)
  showPanel(open)
}
toggle.onclick = togglePanel
showPanel(pref('transcript', true))
function highlight(t) {
  if (!term) return esc(t)
  const clean = String(t || '')
  const at = clean.toLowerCase().indexOf(term)
  if (at < 0) return esc(clean)
  return (
    esc(clean.slice(0, at)) +
    '<mark>' +
    esc(clean.slice(at, at + term.length)) +
    '</mark>' +
    esc(clean.slice(at + term.length))
  )
}
export function setFollow(on = true) {
  following = on
  $('follow').setAttribute('aria-pressed', following)
  $('jump').hidden = following || !!term || mode === 'changes' || mode === 'notes'
}
export function update(t, row, force = false) {
  if (!d) return
  const item =
    mode === 'slides' ? lastBefore(d.views, t) : mode === 'notes' ? lastBefore(d.notes, t) : row
  const node = item ? $('line-' + item.id) : null
  if (node === currentNode && !force) return
  if (currentNode !== node) {
    currentNode?.classList.remove('current')
    currentNode?.removeAttribute('aria-current')
    currentNode = node
    currentNode?.classList.add('current')
    currentNode?.setAttribute('aria-current', 'true')
  }
  if (node && following && !term) {
    const top = node.getBoundingClientRect().top - list.getBoundingClientRect().top
    const h = list.clientHeight
    if (top < 10 || top + Math.min(node.offsetHeight, h * 0.7) > h - 18 || (force && top > h * 0.62)) {
      list.scrollTop += top - Math.max(12, Math.min(h * 0.24, (h - node.offsetHeight) / 2))
    }
  }
}
export function syncTrack(on) {
  list.classList.toggle('original-track', !on)
}
function rowMarkup(r) {
  const hasChange = r.status === 'changed',
    protectedTerm = flagged(r)
  const caption = hasChange
    ? `<div class="line-caption">${icon('wave')} <span class="edit-label">Clarified</span><span class="source-label">Original</span></div>`
    : protectedTerm
      ? `<div class="line-caption warn">${icon('shield')} Original kept</div>`
      : ''
  const showOld = hasChange && (mode === 'changes' || (term && r.original.toLowerCase().includes(term)))
  const actions =
    hasChange || protectedTerm
      ? `<div class="line-actions">
   <button data-do="hear" class="plain">${icon('repeat')}Hear original</button>
   <button data-do="compare" class="plain">${hasChange ? 'Compare' : 'Why?'}</button></div>`
      : ''
  return `<div class="line ${hasChange ? 'changed' : ''}" data-id="${r.id}" id="line-${r.id}" tabindex="0" role="group" aria-label="At ${clock(r.start)}">
   <span class="stamp">${clock(r.start)}</span>
   <div class="line-copy">${caption}<p class="primary-copy">${highlight(r.text || r.original)}</p>
   ${hasChange ? `<p class="source-copy">${highlight(r.original)}</p>` : ''}
   ${showOld ? `<p class="from"><span>Original</span>${highlight(r.original)}</p><p class="edited-copy"><span>Clarity</span>${highlight(r.text)}</p>` : ''}${actions}</div>
 </div>`
}
function slideMarkup(r, i) {
  return `<div class="line slide" data-id="${r.id}" id="line-${r.id}" role="button" tabindex="0">
   <img src="/api/lectures/${d.id}/frames/${r.id}.jpg" alt="" loading="lazy">
   <div class="line-copy"><span class="stamp">${clock(r.start)}</span><p>${highlight(r.title || 'Slide ' + (i + 1))}</p></div></div>`
}
function noteMarkup(n) {
  const { changes: changed, explanation: body } = n
  return `<article class="line note" data-id="${n.id}" id="line-${n.id}" tabindex="0">
    <div class="note-meta"><span>${precise(n.start)}–${precise(n.end)}</span>
    <span>${changed ? changed + ' new reading' + (changed === 1 ? '' : 's') : 'Original audio'}</span></div>
    <h3>${highlight(n.heading)}</h3><p>${highlight(body)}</p>
    <button class="plain" data-do="play">${icon('play')}Play highlight</button>
  </article>`
}
function render() {
  if (!d) return
  currentNode = null
  term = $('query').value.toLowerCase().trim()
  let shown =
    mode === 'notes'
      ? d.notes
      : mode === 'slides'
        ? d.views
        : mode === 'changes'
          ? d.rows.filter((r) => r.status === 'changed')
          : d.rows
  if (term)
    shown = shown.filter((r) =>
      [r.text, r.original, r.title, r.heading, r.explanation].some((t) =>
        t?.toLowerCase().includes(term),
      ),
    )
  $('match-count').textContent = term ? String(shown.length) : ''
  list.innerHTML =
    shown.map(mode === 'slides' ? slideMarkup : mode === 'notes' ? noteMarkup : rowMarkup).join('') ||
    `<div class="empty">${term ? 'No matches in this view.' : mode === 'changes' ? 'The original recording was kept throughout.' : mode === 'slides' ? 'No stable slides were found.' : 'The transcript will appear here when it’s ready.'}</div>`
  list.scrollTop = 0
  markRows()
  update(player.time(), player.getCurrent(), true)
}
export function filter(key) {
  if (key === 'slides' && !d?.views.length) return
  if (key === 'notes' && !d?.notes.length) return
  mode = key
  if (key === 'notes') showPanel(true)
  $('undo-section').hidden = mode !== 'notes' || !d.summary?.settings.parent
  document
    .querySelectorAll('[data-filter]')
    .forEach((b) => b.setAttribute('aria-pressed', key === b.dataset.filter))
  setFollow(!term)
  render()
}
export function showFind(on = true) {
  $('findbox').hidden = !on
  $('find').setAttribute('aria-pressed', on)
  if (on) {
    showPanel(true)
    $('query').focus()
    $('query').select()
  } else {
    $('query').value = ''
    setFollow()
    render()
  }
}
export function mount(data, onCompare, onUndo) {
  d = data
  showPanel(pref('transcript', true))
  d.notes = (data.notes || []).map((item, id) => ({ ...resolveNote(item, data.rows), id }))
  undo = onUndo
  compare = onCompare
  $('changes-count').textContent = d.rows.filter((r) => r.status === 'changed').length
  document.querySelector('[data-filter=slides]').hidden = !d.views.length
  document.querySelector('[data-filter=notes]').hidden = !d.notes.length
  $('findbox').hidden = true
  $('find').setAttribute('aria-pressed', 'false')
  list.classList.toggle('long', d.duration >= 3600)
  $('query').value = term = ''
  filter('all')
}
export function reveal() {
  if (!$('findbox').hidden) showFind(false)
  if (mode === 'changes' || mode === 'notes') filter('all')
  setFollow(true)
  update(player.time(), player.getCurrent(), true)
}
export function prepareHighlight() {
  if (mode === 'notes' || mode === 'slides') filter('all')
}
function selectLine(e) {
  const el = e.target.closest('.line')
  if (!el || !d) return
  const id = +el.dataset.id
  const action = e.target.closest('button')?.dataset.do
  if (!action && e.type === 'click' && !window.getSelection()?.isCollapsed) return
  if (mode === 'notes') {
    const note = d.notes[id]
    if (action === 'play' && d.summary.changes && !player.isMix()) player.choose('mix')
    player.previewRange(note.start, note.end)
    return
  }
  const row = mode === 'slides' ? d.views.find((v) => v.id === id) : d.rows[id]
  if (action === 'compare') {
    compare(row)
    return
  }
  if (action === 'hear') {
    player.replayOriginal(row)
    return
  }
  if (mode !== 'slides' && selectRow(row, e.shiftKey)) return
  if (mode === 'changes' && !player.isMix()) player.choose('mix')
  player.jumpTo(row.start)
}
list.onclick = selectLine
$('undo-range').onclick = () => undo()
list.onkeydown = (e) => {
  if (e.target.classList.contains('line') && ['Enter', ' '].includes(e.key)) {
    e.stopPropagation()
    e.preventDefault()
    selectLine(e)
  }
}
for (const event of ['wheel', 'touchmove'])
  list.addEventListener(event, () => setFollow(false), { passive: true })
list.addEventListener('pointerdown', (e) => {
  if (e.target === list) setFollow(false)
})
$('find').onclick = () => showFind($('findbox').hidden)
$('query').oninput = () => {
  setFollow(!$('query').value)
  render()
}
$('query').onkeydown = (e) => {
  if (e.key === 'Escape') {
    showFind(false)
    $('find').focus()
  }
}
$('clear').onclick = () => showFind(false)
$('follow').onclick = () => {
  if (following) setFollow(false)
  else reveal()
}
$('jump').onclick = reveal
document.querySelectorAll('[data-filter]').forEach((b) => (b.onclick = () => filter(b.dataset.filter)))
