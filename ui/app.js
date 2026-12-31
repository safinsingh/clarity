import { $, api, base, clock, esc, get, pref, reasons, remember, stream, toast } from './common.js'
import { icon } from './icons.js'
import * as player from './player.js'
import * as transcript from './transcript.js'
import * as ranges from './ranges.js'
import * as sliders from './sliders.js'
import { mountStyleEditor, styleSettings, isCustomized } from './styles.js'
import {
  defaults,
  frequencyLabel,
  depthLabel,
  matchesMix,
  precise,
  previewEdit,
  watchRoute,
} from './timing.js'

const modal = $('modal')
const options = { profile: 'wright', voice: 'river', frequency: 70, depth: 70 }
let library,
  lecture = null,
  pending = null,
  generation = 0,
  refreshTimer = 0,
  sample = null,
  audition = null
const label = (key, id) =>
  library[key].find((v) => v.id === id)?.name || (id?.startsWith('saved-') ? 'Saved voice' : id)

function narratorOptions(selected) {
  const choices = library.voices
  const group = (name, list) =>
    list.length
      ? `<optgroup label="${name}">${list
          .map(
            (v) =>
              `<option value="${esc(v.id)}" ${v.id === selected ? 'selected' : ''} ${v.ready === false ? 'disabled' : ''}>${esc(v.name + ' · ' + v.detail)}</option>`,
          )
          .join('')}</optgroup>`
      : ''
  const missing = choices.some((v) => v.id === selected)
    ? ''
    : '<option disabled selected value="">Previous voice unavailable · Choose a voice</option>'
  return (
    missing +
    group(
      'Your ElevenLabs voices',
      choices.filter((v) => v.custom),
    ) +
    group(
      'Stock voices',
      choices.filter((v) => !v.custom),
    )
  )
}
const busy = (j) => j && ['working', 'stopping'].includes(j.state)
const mediaTitle = (title) => title.split(' — ').at(-1)

function show(title, html, wide = false) {
  player.pause()
  $('modal-title').textContent = title
  $('body').innerHTML = html
  modal.classList.toggle('wide', wide)
  if (!modal.open) modal.showModal()
  modal.scrollTop = 0
}
function stopSamples() {
  if (sample) {
    sample.pause()
    URL.revokeObjectURL(sample.src)
    sample = null
  }
  if (audition) {
    audition.pause()
    audition.removeAttribute('src')
    audition.load()
    audition = null
  }
}
modal.addEventListener('close', stopSamples)
$('close').onclick = () => modal.close()
modal.addEventListener('click', (e) => {
  const r = modal.getBoundingClientRect()
  if (
    e.target === modal &&
    (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
  )
    modal.close()
})
function compare(row) {
  if (!row || !lecture) return
  const changed = row.status === 'changed'
  const voice = row.audio?.voice || lecture.summary?.settings.voice
  const delivery =
    row.audio?.model === 'eleven_v4'
      ? 'Eleven v4'
      : row.audio?.model === 'eleven_multilingual_v2'
        ? 'Multilingual v2 · Standard delivery used for timing'
        : 'Multilingual v2 · Standard delivery'
  const section = (
    key,
    name,
    text,
  ) => `<section><h3>${icon(key === 'mix' ? 'wave' : 'mic')}${name}</h3><p>${esc(text)}</p>
  ${key === 'mix' && !changed ? '' : `<button class="plain listen" data-track="${key}">${icon('play')}Play ${name.toLowerCase()}</button>`}</section>`
  show(
    `${changed ? 'Compare wording' : 'Original kept'} · ${clock(row.start)}`,
    `<div class="ab">${section('original', 'Original', row.original)}
 ${section('mix', 'Clarity', changed ? row.text : 'The lecturer’s audio plays here. ' + (reasons[row.reason] || 'No reliable replacement was available.'))}</div>
 ${changed && voice ? `<p class="explain">AI narration · ${esc(label('voices', voice))} · ${delivery}</p>` : ''}
 <p class="explain">${changed ? esc(reasons[row.reason]) + ' Both tracks use the same time window.' : 'The transcript is automatic. Check the slide or listen to the original to confirm the wording.'}</p>`,
    true,
  )
  const buttons = [...modal.querySelectorAll('.listen')]
  const reset = () =>
    buttons.forEach(
      (b) =>
        (b.innerHTML = icon('play') + 'Play ' + (b.dataset.track === 'mix' ? 'clarity' : 'original')),
    )
  buttons.forEach(
    (b) =>
      (b.onclick = async () => {
        const same = audition && !audition.paused && audition.dataset.track === b.dataset.track
        stopSamples()
        reset()
        if (same) return
        const a = (audition = new Audio(stream(lecture, b.dataset.track)))
        a.dataset.track = b.dataset.track
        a.volume = +pref('volume', 0.85)
        a.muted = pref('muted', false)
        a.currentTime = Math.max(0, row.start - 0.045)
        player.applySpeed(a, b.dataset.track === 'mix')
        b.innerHTML = icon('pause') + 'Pause'
        const stop = () => {
          if (a === audition) {
            a.pause()
            reset()
          }
        }
        a.onended = stop
        const check = () => {
          if (a !== audition || a.paused) return
          if (a.currentTime >= row.end) stop()
          else requestAnimationFrame(check)
        }
        try {
          await a.play()
          check()
        } catch {
          reset()
        }
      }),
  )
}
player.onPlayer({
  speedChanged() {
    if (sample) player.applySpeed(sample, true)
    if (audition) player.applySpeed(audition, audition.dataset.track === 'mix')
  },
  mode: transcript.syncTrack,
  tick: transcript.update,
  compare,
  follow: () => transcript.setFollow(true),
})

function hotkeys() {
  const keys = [
    ['Play or pause', 'Space'],
    ['Switch audio track', 'A'],
    ['Replay original', 'R'],
    ['Next change', 'N'],
    ['Back or forward 10 seconds', 'J', 'L'],
    ['Back or forward 5 seconds', '←', '→'],
    ['Highlight a range', 'H'],
    ['Set highlight start or end', 'I', 'O'],
    ['Extend highlight', 'Shift', 'Click line'],
    ['Cancel highlighting', 'Esc'],
    ['Show or hide transcript', 'T'],
    ['Search transcript', '/'],
    ['Captions', 'C'],
    ['Mute', 'M'],
    ['Full screen', 'F'],
    ['Keyboard shortcuts', '?'],
  ]
  show(
    'Keyboard shortcuts',
    `<div class="keylist">${keys.map(([s, ...k]) => `<div>${s}</div><div>${k.map((v) => `<kbd>${v}</kbd>`).join(' ')}</div>`).join('')}</div>`,
  )
}
$('help').onclick = hotkeys
document.addEventListener('keydown', (e) => {
  if (
    modal.open ||
    e.metaKey ||
    e.altKey ||
    e.ctrlKey ||
    /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)
  )
    return
  const key = e.key.toLowerCase()
  if (key === '?') {
    hotkeys()
    return
  }
  if (!lecture || e.defaultPrevented) return
  if (key === ' ' && e.target.matches('button:focus-visible')) return
  const action = {
    k: player.toggle,
    ' ': player.toggle,
    r: () => player.replayOriginal(),
    a: () => player.choose(player.isMix() ? 'original' : 'mix'),
    n: player.nextChange,
    h: ranges.toggleRange,
    i: () => ranges.mark(0),
    o: () => ranges.mark(1),
    escape: () => {
      if (ranges.editing()) ranges.close()
    },
    j: () => player.seek(player.time() - 10),
    l: () => player.seek(player.time() + 10),
    arrowleft: () => player.seek(player.time() - 5),
    arrowright: () => player.seek(player.time() + 5),
    t: transcript.togglePanel,
    '/': () => transcript.showFind(),
    m: () => $('mute').click(),
    f: () => $('fullscreen').click(),
    c: () => $('captions').click(),
  }[key]
  if (action) {
    e.preventDefault()
    action()
  }
})

function download() {
  const d = lecture,
    ready = d.summary?.changes > 0
  const link = (type, url, title, detail) =>
    `<a class="dl-link" href="${url}" download>${icon(type)}<span><strong>${title}</strong><small>${detail}</small></span></a>`
  const format = d.video ? 'MP4 video' : 'M4A audio'
  show(
    'Download',
    `${ready ? link('wave', stream(d, 'mix') + '?download=true', 'Clarity ' + format, 'Includes the selected narration and original passages.') : ''}
 ${link('mic', stream(d, 'original') + '?download=true', 'Original ' + format, 'The source recording with no narration changes.')}
 ${d.selected ? link('text', '/api/' + base(d) + '/transcript/' + d.selected, 'Timed captions', 'A WebVTT file matched to this mix.') : ''}`,
  )
}
$('download').onclick = download
function versionText(v) {
  const s = { ...defaults, ...v.settings }
  const scope = s.manual
    ? 'Highlights only'
    : s.ranges?.length
      ? 'Clarification · ' + s.ranges.map(([a, b]) => precise(a) + '–' + precise(b)).join(', ')
      : s.stop
        ? clock(s.start) + '–' + clock(s.stop)
        : 'Full lecture'
  const style = label('profiles', s.profile) + (isCustomized(s) ? ' (edited)' : '')
  const level = s.manual ? '' : s.frequency + '/' + s.depth
  const previous = !s.expressive || s.adaptive_terms ? 'Legacy' : ''
  return esc(
    [style, label('voices', s.voice), level, scope, s.model_config_id && 'Custom models', previous]
      .filter(Boolean)
      .join(' · '),
  )
}
async function useMix(d, version) {
  const v = d.versions.find((v) => v.id === version)
  if (!v) return
  try {
    await get(base(d) + '/use/' + version, {})
    const s = v.settings,
      t = player.time()
    const to = s.ranges?.length
      ? s.ranges[0][0]
      : s.stop && (t < s.start || t >= s.stop)
        ? s.start
        : t
    modal.close()
    history.replaceState(null, '', '#watch/' + d.id)
    await openLecture(d.id, version, to, 'mix')
    if (s.ranges?.length) transcript.filter('notes')
  } catch (e) {
    modal.close()
    toast(e.message)
  }
}
function editSettings(add = false) {
  if (busy(pending)) {
    toast('Wait for the current recording to finish or stop it first.')
    return
  }
  const d = add ? null : lecture
  const s = d?.summary?.settings || { ...options, ...pref('options', {}) }
  const start = d ? Math.floor(player.time()) : 0
  const end = d ? Math.min(start + 300, d.duration) : 300
  const canPreview = !d || (end - start >= 20 && d.duration > 300)
  let local = false,
    file = null,
    submitting = false,
    previewing = 0
  const input = add
    ? `<nav id="source-pick">
   <button type="button" id="link-source" aria-pressed="true">${icon('link')} YouTube link</button>
   <button type="button" id="file-source" aria-pressed="false">${icon('folder')} Local file</button></nav>
   <label class="field" id="link-field"><input id="url" type="url" required aria-label="YouTube link" placeholder="Paste a YouTube video link" autocomplete="off"></label>
   <div class="field" id="file-field" hidden><label id="file-label" for="file">${icon('upload')}<span id="file-name">Drop a recording or choose a file</span>
   <input type="file" id="file" accept="video/*,audio/*,.mkv,.m4v,.m4a"></label></div>`
    : ''
  const edit = d?.selected && previewEdit(d.rows, player.time())
  const versions = d?.versions || []
  const findMix = (choices) =>
    versions.find((v) => matchesMix(v, { ...choices, model_config_id: library.model_config_id }))
  const saved =
    versions.length > 1
      ? `<details class="saved"><summary class="field-name">Saved mixes · ${versions.length} ${icon('down')}</summary>${versions
          .map(
            (
              v,
            ) => `<button type="button" data-version="${v.id}" aria-pressed="${d.selected === v.id}">
  ${icon(v.id === d.selected ? 'check' : 'wave')}<span>${versionText(v)}</span><small>${v.changes} ${v.changes === 1 ? 'change' : 'changes'}</small></button>`,
          )
          .join('')}</details>`
      : ''
  show(
    add ? 'New lecture' : 'Narration',
    `<form id="options">
  ${input}${saved}
  <div class="field" id="style-editor"></div>
  <div class="field">
    <div class="voice-label"><label for="voice" class="field-name">Voice</label>
      <button type="button" id="sync-voices" title="Refresh saved voices from your ElevenLabs account">Sync ElevenLabs voices</button></div>
    <div class="inline"><select id="voice" required>${narratorOptions(s.voice)}</select>
    <button class="outline" type="button" id="preview">${icon('play')} Preview</button></div>
    <p class="description voice-note" id="voice-note" hidden></p>
  </div>
  ${
    edit
      ? `<div class="preview-line">
    <button type="button" class="plain" id="preview-edit" title="${esc(edit.text)}">${icon('play')} Hear edit at ${clock(edit.start)}</button>
    <span class="description" id="preview-status" role="status">Uses the saved wording</span>
  </div>`
      : ''
  }
  <label class="voice-speed" for="voice-speed">
    <span><span class="field-name">Clarity speed</span>
    <span class="description">Multiplies audio and video speed for every Clarified clip. Applies immediately.</span></span>
    <select class="select" id="voice-speed" aria-label="Clarity speed">
      ${player.voiceRates.map((rate) => `<option value="${rate}" ${rate === player.voiceSpeed ? 'selected' : ''}>${rate}×</option>`).join('')}
    </select>
  </label>
  <details id="preferences" ${add ? '' : 'open'}>
    <summary>Preferences ${icon('down')}</summary>
    <div class="adjustments" id="global-sliders"></div>
  <label class="field"><span class="field-name">Apply to</span><select id="scope">
    <option value="full">Entire lecture</option>${canPreview ? `<option value="sample">${d ? 'Sample from ' + clock(start) + ' to ' + clock(end) : 'First 5 minutes'}</option>` : ''}
    <option value="manual">Only sections I highlight</option>
  </select></label>
  <p class="description" id="manual-hint" hidden>Prepare the transcript and slides first. Your narration settings will apply when you generate a Clarification.</p>
  </details>
  ${add ? '<p class="priv">Choose recordings you can share with ElevenLabs for audio and OpenAI or Anthropic for text.</p>' : ''}
  <p class="error-msg" id="key-hint" hidden></p>
  <div class="narration-actions">
    <div class="error-msg" id="form-error" role="alert" hidden></div>
    <button type="submit" id="submit" class="primary">${icon('wave')} ${add ? 'Prepare lecture' : 'Create mix'}</button>
  </div>
 </form>`,
  )
  const form = $('options'),
    action = $('submit')
  sliders.mountSliders($('global-sliders'), s, '', () => updateAction())
  const style = mountStyleEditor(library, d?.summary?.settings, s.profile, () => updateAction())
  const settings = () => ({
    ...sliders.values(),
    voice: $('voice').value,
    ...style.value(),
  })
  const warn = (e) => {
    if (!modal.open || !$('form-error')) return
    $('form-error').textContent = e.message
    $('form-error').hidden = false
  }
  let activePreview = null
  function resetPreview() {
    if (!form.isConnected) return
    previewing++
    stopSamples()
    activePreview = null
    $('preview').innerHTML = icon('play') + ' Preview'
    $('preview').disabled = false
    if (edit) {
      $('preview-edit').innerHTML = icon('play') + ' Hear edit at ' + clock(edit.start)
      $('preview-edit').disabled = false
      $('preview-status').textContent = 'Uses the saved wording'
    }
  }
  if (add) {
    function source(isFile) {
      local = isFile
      $('link-source').setAttribute('aria-pressed', !local)
      $('file-source').setAttribute('aria-pressed', local)
      $('link-field').hidden = local
      $('file-field').hidden = !local
      $('url').disabled = local
      if (!local) $('url').focus()
    }
    $('file-source').onclick = () => source(true)
    $('link-source').onclick = () => source(false)
    $('file').onchange = (e) => {
      file = e.target.files[0]
      $('file-name').textContent = file?.name || 'Choose a file'
    }
    const drop = $('file-label')
    drop.ondragover = (e) => {
      e.preventDefault()
      drop.classList.add('drag')
    }
    drop.ondragleave = () => drop.classList.remove('drag')
    drop.ondrop = (e) => {
      e.preventDefault()
      drop.classList.remove('drag')
      file = e.dataTransfer.files[0]
      $('file-name').textContent = file?.name || 'Choose a file'
    }
    $('url').focus()
  }
  function updateAction() {
    if (submitting) return
    resetPreview()
    const choices = settings()
    const current = library.voices.find((v) => v.id === choices.voice)
    const note = $('voice-note')
    const unavailable = !current || current.ready === false
    note.hidden = !unavailable && !current?.custom
    note.textContent = unavailable
      ? 'Choose an available voice or finish verification in ElevenLabs and sync again.'
      : 'Use a cloned voice only with the speaker’s permission.'
    const connected = library.connected
    $('sync-voices').disabled = !connected.ELEVENLABS_API_KEY
    $('preview').disabled = unavailable || !connected.ELEVENLABS_API_KEY
    if (edit) $('preview-edit').disabled = unavailable
    const sample = $('scope').value === 'sample'
    const manual = $('scope').value === 'manual'
    $('manual-hint').hidden = !manual
    const existing = findMix({
      ...choices,
      manual,
      start: sample ? start : 0,
      stop: sample ? end : 0,
    })
    const missing = []
    if (!connected.ELEVENLABS_API_KEY) missing.push('ELEVENLABS_API_KEY')
    if (!manual && choices.frequency && !connected.OPENAI_API_KEY && !connected.ANTHROPIC_API_KEY)
      missing.push('either OPENAI_API_KEY or ANTHROPIC_API_KEY')
    const hint = $('key-hint')
    hint.hidden = !missing.length || !!existing
    hint.textContent = missing.length
      ? 'Set ' + missing.join(' and ') + ' in .env.local, then refresh.'
      : ''
    action.disabled = !existing && (unavailable || !!missing.length)
    action.textContent = existing
      ? 'Use saved mix'
      : manual
        ? 'Prepare for highlights'
        : sample
          ? 'Create sample'
          : add
            ? 'Prepare lecture'
            : 'Create mix'
  }
  $('sync-voices').onclick = async (event) => {
    const b = event.currentTarget
    b.disabled = true
    b.textContent = 'Syncing…'
    try {
      const voices = await get('voices/sync', {})
      if (!b.isConnected || !modal.open) return
      const prev = $('voice').value || s.voice
      library.voices = voices
      $('voice').innerHTML = narratorOptions(prev)
      updateAction()
      const n = voices.filter((v) => v.custom && v.ready).length
      toast(
        n
          ? `${n} saved voice${n === 1 ? '' : 's'} available`
          : 'No verified voices found in this workspace.',
      )
    } catch (e) {
      if (b.isConnected) warn(e)
    } finally {
      b.disabled = false
      b.textContent = 'Sync ElevenLabs voices'
    }
  }
  $('voice-speed').onchange = (e) => player.setVoiceSpeed(Number(e.target.value))
  form.onchange = (e) => {
    if (e.target === $('voice-speed')) return
    if (!$('style-editor').contains(e.target)) updateAction()
  }
  form.addEventListener('modelschange', updateAction)
  updateAction()
  async function hear(useEdit) {
    const b = $(useEdit ? 'preview-edit' : 'preview')
    const stop = b === activePreview
    resetPreview()
    if (stop) return
    $('form-error').hidden = true
    activePreview = b
    const id = previewing
    const opts = settings()
    const path = useEdit ? `${base(d)}/sample/${d.selected}/${edit.id}` : 'sample'
    b.innerHTML = '<span class="spinner"></span> Loading'
    $('preview').disabled = true
    if (edit) $('preview-edit').disabled = true
    if (useEdit) $('preview-status').textContent = 'Fitting the saved wording…'
    try {
      const resp = await api(path, opts)
      const blob = await resp.blob()
      if (previewing !== id || !modal.open || !b.isConnected) return
      if (useEdit) {
        $('preview-status').textContent =
          resp.headers.get('X-Clarity-Model') === 'eleven_v4' ? 'Eleven v4' : 'Timing fallback'
      }
      sample = new Audio(URL.createObjectURL(blob))
      player.applySpeed(sample, true)
      sample.onended = () => {
        if (id === previewing) resetPreview()
      }
      sample.volume = +pref('volume', 0.85)
      sample.muted = pref('muted', false)
      b.innerHTML = icon('pause') + ' Stop'
      $('preview').disabled = false
      if (edit) $('preview-edit').disabled = false
      await sample.play()
    } catch (e) {
      if (id === previewing && b.isConnected && modal.open) {
        resetPreview()
        warn(e)
      }
    }
  }
  $('preview').onclick = () => hear(false)
  if (edit) $('preview-edit').onclick = () => hear(true)
  form
    .querySelectorAll('[data-version]')
    .forEach((b) => (b.onclick = () => useMix(d, b.dataset.version)))
  function saveChoices({ profile, voice, frequency, depth }) {
    style.rememberCurrent()
    remember('options', { profile, voice, frequency, depth })
  }
  form.onsubmit = async (e) => {
    e.preventDefault()
    if (submitting || action.disabled) return
    submitting = true
    const chosen = settings()
    const partial = $('scope').value === 'sample'
    const settingsBody = {
      ...chosen,
      manual: $('scope').value === 'manual',
      start: partial ? start : 0,
      stop: partial ? end : 0,
    }
    const old = action.textContent
    $('form-error').hidden = true
    resetPreview()
    action.disabled = true
    action.textContent = local ? 'Importing file…' : 'Preparing…'
    try {
      if (!add) {
        const existing = findMix(settingsBody)
        if (existing) {
          saveChoices(chosen)
          await useMix(d, existing.id)
          return
        }
        pending = await get(base(d) + '/mix', settingsBody)
      } else if (local) {
        if (!file) throw Error('Choose a video or audio file first.')
        const resp = await api('file', null, {
          method: 'POST',
          body: file,
          headers: {
            'X-Clarity': '1',
            'Content-Type': 'application/octet-stream',
            'X-Filename': encodeURIComponent(file.name),
            'X-Clarity-Settings': encodeURIComponent(JSON.stringify(settingsBody)),
          },
        })
        pending = await resp.json()
      } else {
        const url = $('url').value.trim()
        if (!url) throw Error('Paste a YouTube link or choose a local file.')
        pending = await get('link', { url, settings: settingsBody })
      }
      saveChoices(chosen)
      modal.close()
      if (add && location.hash !== '#library') location.hash = '#library'
      monitor()
    } catch (error) {
      submitting = false
      warn(error)
      action.disabled = false
      action.textContent = old
    }
  }
}
$('settings').onclick = () => editSettings()
$('add').onclick = $('first-add').onclick = () => editSettings(true)

async function clarify(spans) {
  if (!lecture?.selected || busy(pending))
    throw Error('Wait for the current mix to finish, then try again.')
  const { voice } = lecture.summary.settings
  const settings = {
    ...styleSettings(lecture.summary.settings),
    voice,
    ...sliders.values('local-'),
    ranges: spans,
    parent: lecture.selected,
  }
  pending = await get(base(lecture) + '/mix', settings)
  ranges.close()
  monitor()
}
function displayJob() {
  const j = pending
  $('activity').hidden = !j || j.state === 'ready'
  if ($('activity').hidden) return
  const running = busy(j)
  $('activity').classList.toggle('problem', !running)
  $('job-label').textContent = j.label + (j.title ? ' · ' + mediaTitle(j.title) : '')
  $('job-detail').textContent = j.detail
  $('progress').value = j.fraction
  $('progress').hidden = $('percent').hidden = !running
  $('percent').textContent = Math.round(j.fraction * 100) + '%'
  $('job-icon').innerHTML = running ? '<span class="spinner"></span>' : icon('alert')
  $('job-action').textContent = running ? 'Stop' : j.state === 'error' ? 'Try again' : 'Resume'
  $('job-action').disabled = j.state === 'stopping'
  $('dismiss-job').hidden = running
}
$('dismiss-job').onclick = () => {
  remember('dismissed', pending.token)
  pending = null
  displayJob()
}
$('job-action').onclick = async () => {
  try {
    pending = await get('job/' + pending.token + (busy(pending) ? '/stop' : '/resume'), {})
    monitor()
  } catch (e) {
    toast(e.message)
  }
}
function monitor() {
  clearTimeout(refreshTimer)
  displayJob()
  if (!busy(pending)) return
  const token = pending.token
  refreshTimer = setTimeout(async () => {
    try {
      const j = await get('job')
      if (!j || token !== pending?.token) return
      pending = j
      displayJob()
      if (j.state === 'ready') {
        library = await get('status')
        const isSelection = Boolean(j.settings.ranges?.length)
        const position = isSelection
          ? j.settings.ranges[0][0]
          : j.settings.stop
            ? j.settings.start
            : lecture?.id === j.code
              ? player.time()
              : j.settings.start
        if (lecture?.id === j.code && !player.playing()) {
          history.replaceState(null, '', '#watch/' + j.code)
          await openLecture(j.code, j.version, position)
          if (isSelection && lecture?.selected === j.version) {
            transcript.filter('notes')
            const n = lecture.summary.rangeChanges
            if (n && !player.isMix()) player.choose('mix')
            toast(
              n
                ? n + ' new reading' + (n === 1 ? '' : 's') + ' in your highlights.'
                : 'No new reading fit safely. See Notes for your highlights.',
            )
          }
        } else if (!lecture) {
          location.hash = '#watch/' + j.code
        } else toast('Your new mix is ready in the library.')
      } else if (!busy(j)) {
        library = await get('status')
        if (!lecture) renderLibrary()
      } else monitor()
    } catch {
      refreshTimer = setTimeout(monitor, 1500)
    }
  }, 950)
}
function renderLibrary() {
  player.closePlayer()
  ranges.mount(null, null)
  lecture = null
  $('library').hidden = false
  $('watch').hidden = $('loading').hidden = true
  document.title = 'Library · Clarity'
  document.querySelector('.library-link').setAttribute('aria-current', 'page')
  const list = library.library
  $('lib-caption').textContent = list.length
    ? list.length + ' recording' + (list.length === 1 ? '' : 's') + ' on this device'
    : ''
  $('blank').hidden = !!list.length
  $('shelf').innerHTML = list
    .map((d) => {
      const v = d.versions.find((v) => v.id === d.current)
      const at = pref('pos.' + d.id, 0)
      return `<a class="book" href="#watch/${d.id}"><div class="cover">${icon('wave')}
  ${d.cover != null ? `<img alt="" src="/api/${base(d)}/frames/${d.cover}.jpg">` : ''}
  <span class="duration">${clock(d.duration)}</span>
  <span class="read" style="width:${(100 * at) / d.duration}%"></span></div>
  <div class="book-copy"><h3>${esc(d.title)}</h3>
  <p>${v ? versionText(v) : 'Original recording'}</p></div></a>`
    })
    .join('')
  const budgets = [
    ['OpenAI', library.budget, library.connected.OPENAI_API_KEY],
    ['Claude', library.claude_budget, library.connected.ANTHROPIC_API_KEY],
  ].filter(([, budget, connected]) => budget && (connected || budget.estimated))
  const prices = budgets.map(([name, b]) => `${name} $${b.estimated.toFixed(2)} of $${b.limit}`)
  $('spending').textContent = prices.length
    ? prices.join(' · ') +
      ' estimated' +
      (budgets.some(([, b]) => b.pending) ? ' including pending' : '')
    : ''
}
async function openLecture(code, version = '', at = null, track) {
  const id = ++generation
  const d = await get(
    'lectures/' +
      encodeURIComponent(code) +
      (version ? '?version=' + encodeURIComponent(version) : ''),
  )
  if (id !== generation) return
  lecture = d
  document.querySelector('.library-link').removeAttribute('aria-current')
  $('library').hidden = $('loading').hidden = true
  $('watch').hidden = false
  const title = mediaTitle(d.title),
    sub = d.title === title ? '' : d.title.slice(0, -title.length - 3)
  document.title = title + ' · Clarity'
  $('title').textContent = title
  $('eyebrow').innerHTML =
    (sub ? esc(sub) + ' <span class="sep">/</span> ' : '') +
    (d.kind === 'youtube'
      ? `<a href="https://www.youtube.com/watch?v=${d.id}" rel="noreferrer" target="_blank">YouTube ${icon('external')}</a>`
      : 'Local recording')
  const s = d.summary?.settings
  $('voice-summary').textContent = s
    ? label('profiles', s.profile) + ' · ' + label('voices', s.voice)
    : 'Narration'
  $('settings').setAttribute('aria-label', 'Narration · ' + $('voice-summary').textContent)
  ranges.mount(d, clarify, transcript.prepareHighlight)
  const updateLabels = (values) => {
    $('range-settings-summary').textContent =
      'Frequency · ' + frequencyLabel(values.frequency) + '   /   Depth · ' + depthLabel(values.depth)
  }
  sliders.mountSliders($('local-sliders'), s || defaults, 'local-', updateLabels)
  updateLabels(sliders.values('local-'))
  $('range-options').open = false
  transcript.mount(d, compare, () => useMix(d, s.parent))
  if (s?.stop)
    $('eyebrow').insertAdjacentHTML(
      'beforeend',
      `<span class="sample-tag">Sample · ${clock(s.start)}–${clock(s.stop)}</span>`,
    )
  const pos = at ?? pref('pos.' + d.id, s?.start || 0)
  player.openPlayer(d, pos, track)
  if (s?.manual) ranges.toggleRange()
  if (s?.parent && d.notes?.length) transcript.filter('notes')
  remember('last', d.id)
  if (d.summary?.warnings) toast('Some voice requests failed. Original passages were kept.')
}
async function route() {
  if (modal.open) modal.close()
  try {
    library = await get('status')
    if (
      !pending &&
      library.job &&
      (busy(library.job) || library.job.token !== pref('dismissed', ''))
    ) {
      pending = library.job
      monitor()
    }
    const h = location.hash,
      found = watchRoute(h)
    const code = found?.code || (!h && pref('last', '')) || (!h && library.library[0]?.id)
    const item = library.library.find((v) => v.id === code)
    if (item) {
      const version = item.versions.find((v) => v.id === found?.version)?.id || ''
      const track = found?.track || (version ? 'mix' : undefined)
      await openLecture(code, version, found?.at ?? null, track)
    } else {
      generation++
      renderLibrary()
      if (!h && !library.library.length && !pending) editSettings(true)
    }
  } catch (e) {
    $('loading').textContent = 'Couldn’t load Clarity. Restart Clarity and refresh.'
    toast(e.message)
  }
}
window.addEventListener('hashchange', route)
// A second tab or the browser's Back button can leave a previous model choice in memory.
async function refreshModels() {
  if (!library) return
  try {
    const status = await get('status')
    if (library.model_config_id !== status.model_config_id) {
      library.model_config_id = status.model_config_id
      if (modal.open) $('options')?.dispatchEvent(new Event('modelschange'))
    }
  } catch (error) {
    toast(error.message)
  }
}
window.addEventListener('storage', (e) => {
  if (e.key === 'clarity.modelsChanged') refreshModels()
})
window.addEventListener('pageshow', (e) => {
  if (e.persisted) refreshModels()
})
route()
