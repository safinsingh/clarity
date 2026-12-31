import { icon } from './icons.js'
import { estimate, scoreStyle, selection } from './costs.js'
import { $, api, base, clock, esc, get, pref, remember } from './common.js'
import { parseTime, precise } from './timing.js'

let status,
  catalog,
  report,
  repeat,
  poll,
  playing,
  currentCases = [],
  dirty = false,
  saving = false,
  grading = false
const option = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`
const active = (j) => j && ['working', 'stopping'].includes(j.state)
const taskName = (k) => catalog.roles[k]
const name = (c) => c.model + ' · ' + (c.effort || 'default')
function shortName(id) {
  const gpt = /^gpt-(6(?:\.\d+)?)-(luna|terra|sol|astra)$/.exec(id)
  const claude = /^claude-(opus|sonnet|haiku)-(\d+)-(\d+)$/.exec(id)
  const title = (word) => word[0].toUpperCase() + word.slice(1)
  if (gpt) return title(gpt[2]) + ' ' + gpt[1]
  if (claude) return title(claude[1]) + ' ' + claude[2] + '.' + claude[3]
  return id
}
const money = (n) => (n == null ? '—' : n === 0 ? '$0' : n < 0.0001 ? '<$0.0001' : '$' + n.toFixed(4))
const time = (q) =>
  q.spans ? q.spans.map(time).join(' + ') : precise(q.start) + '–' + precise(q.stop)
const chosen = () => status.library.find((d) => d.id === $('source').value)
const roles = () => Object.keys(catalog.defaults)
const visibleRoles = () => roles().filter((k) => report.roles.includes(k))
const isClaude = (model) => /^claude-/i.test(model)
const explanations = {
  terms: 'Each corrected occurrence counts. Extra substitutions count as disagreements.',
  blocks: 'A short rewrite needs a meaningful change and approval from the reviewer.',
  scenes: 'All models use the same outline. The reviewer checks for meaning, delivery and fit.',
  verify:
    'The verifier must recognize faithful rewrites and reject changes to the lecturer’s claims.',
  context:
    'Scores initially compare suggested pronunciations. Listen and rate them to refine the results.',
}
function message(s = '') {
  $('error').hidden = !s
  $('error').textContent = s
  if (s) $('error').scrollIntoView({ block: 'nearest' })
}
function handle(fn) {
  return async (...args) => {
    try {
      message()
      await fn(...args)
    } catch (e) {
      message(e.message)
    }
  }
}
function view(id) {
  stop()
  for (const v of ['empty', 'setup', 'running', 'report']) $(v).hidden = v !== id
  $('new').hidden = id !== 'report'
  if (id !== 'report') report = null
  updateConfiguration()
  $('history').hidden = id === 'running' || !catalog.reports.length
}
function stop() {
  if (!playing) return
  const { audio, button, url, label } = playing
  playing = null
  audio.pause()
  audio.removeAttribute('src')
  audio.load()
  if (url) URL.revokeObjectURL(url)
  button.classList.remove('playing')
  button.textContent = label
}
async function play(button, src, start = 0, end = Infinity) {
  const same = playing?.button === button
  stop()
  if (same) return
  const audio = new Audio()
  playing = { audio, button, label: button.textContent }
  button.classList.add('playing')
  button.textContent = 'Stop'
  try {
    if (typeof src === 'function') {
      const blob = await src()
      if (playing?.audio !== audio) return
      playing.url = URL.createObjectURL(blob)
      audio.src = playing.url
    } else audio.src = src
    audio.currentTime = start
    audio.volume = Number(pref('volume', 0.85))
    audio.onended = () => {
      if (playing?.audio === audio) stop()
    }
    const tick = () => {
      if (playing?.audio !== audio) return
      if (audio.currentTime >= end) stop()
      else requestAnimationFrame(tick)
    }
    await audio.play()
    tick()
  } catch (e) {
    if (playing?.audio === audio) {
      stop()
      throw e
    }
  }
}
function clip() {
  const d = chosen(),
    start = parseTime($('start').value),
    stop = parseTime($('stop').value)
  if (
    !Number.isFinite(start + stop) ||
    start < 0 ||
    stop <= start ||
    stop > d.duration + 0.001 ||
    stop - start > 300
  )
    throw Error('Enter a valid clip up to five minutes long, within the lecture.')
  return { start, stop }
}
function setClip(q = {}) {
  stop()
  const d = chosen()
  $('start').value = precise(q.start || 0)
  $('stop').value = precise(q.stop || Math.min(150, d.duration))
  $('duration').textContent = `${clock(d.duration)} recording · Choose up to five minutes.`
}

function modelFields(candidate = {}, role) {
  const row = document.createElement('div')
  const label = role ? taskName(role) : 'Candidate'
  row.className = role ? 'route' : 'model'
  if (role) row.dataset.role = role
  row.innerHTML = `${role ? `<strong>${esc(label)}</strong>` : ''}
    <select class="preset" aria-label="${esc(label)} model">${catalog.models.map((c) => option(c.model, c.model)).join('')}${option('', 'Other model…')}</select>
    <select class="effort" aria-label="${esc(label)} reasoning">${['', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh'].map((e) => option(e, e ? e[0].toUpperCase() + e.slice(1) : 'Default')).join('')}</select>
    ${role ? '<span class="suggestion"></span>' : `<button type="button" class="iconbtn remove" aria-label="Remove model" title="Remove model">${icon('close')}</button>`}
    <div class="custom" hidden>
      <label>Model ID<input class="model-id" maxlength="128" required autocomplete="off" spellcheck="false"></label>
      ${['Input', 'Output'].map((t) => `<label>${t} $/M<input type="number" min="0" max="10000" step="0.001" required class="price" aria-label="${t} price per million tokens"></label>`).join('')}
    </div>`
  const preset = row.querySelector('.preset'),
    effort = row.querySelector('.effort'),
    custom = row.querySelector('.custom'),
    input = custom.querySelector('input')
  const presetFor = (id) => catalog.models.find((c) => c.model === id)
  function setEffort(value) {
    effort.disabled = isClaude(preset.value || input.value.trim())
    effort.value = effort.disabled ? '' : value
  }
  function choose(initial) {
    preset.title = preset.value
    custom.hidden = !!preset.value
    for (const field of custom.querySelectorAll('input')) field.disabled = custom.hidden
    const original = preset.value === candidate.model
    const [defaultModel, defaultEffort] = catalog.defaults[role] ?? []
    const fallback = preset.value === defaultModel ? defaultEffort : presetFor(preset.value)?.effort
    setEffort(initial || original ? (candidate.effort ?? '') : (fallback ?? ''))
    if (!initial && !custom.hidden) input.focus()
  }
  preset.value = presetFor(candidate.model)?.model || ''
  input.value = preset.value ? '' : candidate.model || ''
  custom
    .querySelectorAll('.price')
    .forEach(
      (p, i) => (p.value = preset.value ? '' : (candidate[i ? 'output_price' : 'input_price'] ?? '')),
    )
  choose(true)
  input.oninput = () => setEffort(effort.value)
  preset.onchange = () => choose(false)
  return row
}

function fieldsValue(row) {
  const preset = row.querySelector('.preset').value
  const c = catalog.models.find((m) => m.model === preset)
  const [a, b] = row.querySelectorAll('.price')
  return {
    model: preset || row.querySelector('.model-id').value.trim(),
    effort: row.querySelector('.effort').value,
    input_price: c?.input_price ?? +a.value,
    output_price: c?.output_price ?? +b.value,
  }
}

const fixed = {
  planning: 'Scene planning',
  review: 'Scene review',
  delivery: 'Delivery',
  audit: 'Final review',
  refine: 'Second look',
  other: 'Other fixed work',
}
const emptyReason = {
  terms: 'No distinct corrections were found. Try a clip with repeated technical names.',
  blocks: 'No independent phrases passed reference review. Try a clip with complete sentences.',
  scenes:
    'No scene drafts passed reference review. Try another section with a sustained explanation.',
  verify: 'No approved rewrites were available to pair with altered claims.',
  context:
    'No ambiguous labels had a reliable reference reading. Straightforward notation is handled locally.',
}
const price = (n) => (n == null ? 'Incomplete' : '$' + n.toFixed(n > 0 && n < 0.01 ? 4 : 2))
let counts = {}
function why(key) {
  if (report.workload && !(counts[key] ?? report.workload.rows[key]?.calls))
    return 'Unused in this mix'
  const trials = report.runs.map((run) => run[key])
  if (trials.every((t) => t.error)) return 'Model errors'
  if (!trials.some((t) => t.total)) return 'No examples'
  if (trials.every((t) => t.error || t.reason === 'Too few examples'))
    return key === 'terms' ? 'Too few distinct terms' : 'Too few examples'
  if (trials.every((t) => t.error || t.reason === 'Below threshold')) return 'Below minimum score'
  return 'No qualifying model'
}
function setupProjection() {
  counts = {}
  const usage = report.workload
  $('projection').hidden = !usage
  $('total-note').hidden = !usage
  $('no-profile').hidden = !!usage
  if (!usage) return
  $('minutes').value = (usage.seconds / 60).toFixed(2)
  const source =
    usage.kind === 'reconstructed'
      ? 'Reconstructed from saved lecture runs'
      : 'Recorded on a full mix'
  $('usage-source').textContent =
    `${source} · ${clock(usage.seconds)} · ${usage.frequency}/${usage.depth}. Edit calls for this reference length. Tokens scale with calls. The prices reflect your selected length.`
  const rows = [...new Set([...roles(), ...Object.keys(usage.rows)])]
  $('usage-table').querySelector('tbody').innerHTML = rows
    .map((k) => {
      const label = taskName(k) || fixed[k] || k,
        line = usage.rows[k],
        sample = report.unused?.[k]?.sample
      const note = !roles().includes(k)
        ? 'Fixed model'
        : !line
          ? sample
            ? 'Clip estimate if used'
            : 'No usage sample'
          : line.missing
            ? 'Missing receipts'
            : ''
      return `<tr data-usage="${esc(k)}"><th scope="row">${esc(label)}${note ? '<small>' + note + '</small>' : ''}</th>
   <td><input type="number" min="0" step="1" max="1000000" aria-label="${esc(label)} calls" value="${line?.calls ?? 0}" ${!line && !sample ? 'disabled' : ''} required></td><td></td><td></td><td></td><td></td></tr>`
    })
    .join('')
  $('usage-note').textContent =
    'Fixed stages stay on their dedicated models. The benchmark does not evaluate outlines, repair quality or vocal delivery. Estimates use the same tokens per call, excluding transcription, synthesis and cache discounts. Adjustments reset when you switch reports.'
}
function project() {
  if (!report?.workload || $('projection').hidden) return
  const inputs = [...$('usage-table').querySelectorAll('input'), $('minutes')]
  if (!inputs.every((el) => el.validity.valid) || (dirty && !$('configuration').checkValidity())) {
    $('current-price').textContent = $('suggested-price').textContent = '—'
    $('savings').textContent = ''
    $('matrix').tFoot?.remove()
    for (const tr of $('usage-table').querySelectorAll('tr[data-usage]'))
      tr.cells[4].textContent = tr.cells[5].textContent = '—'
    return
  }
  const configured = dirty
    ? Object.fromEntries([...$('routes').children].map((row) => [row.dataset.role, fieldsValue(row)]))
    : catalog.configuration
  const total = estimate(report, counts, +$('minutes').value, configured, catalog.models)
  $('matrix').createTFoot().innerHTML =
    `<tr><th scope="row">Lecture total<small>${esc(+$('minutes').value)} min</small></th>${total.totals.map((x) => `<td>${price(x)}</td>`).join('')}</tr>`
  $('current-price').textContent = price(total.current)
  $('current-price').previousElementSibling.textContent = dirty ? 'Edited' : 'Current'
  $('suggested-price').textContent = price(total.suggested)
  const difference = total.current - total.suggested
  $('savings').textContent =
    total.current == null || total.suggested == null || Math.abs(difference) < 0.005
      ? ''
      : price(Math.abs(difference)) + (difference > 0 ? ' less' : ' more')
  for (const tr of $('usage-table').querySelectorAll('tr[data-usage]')) {
    const k = tr.dataset.usage,
      row = total.rows[k],
      missing = row.calls && report.workload.rows[k]?.missing
    tr.cells[2].textContent = missing ? '—' : row.input.toLocaleString()
    tr.cells[3].textContent = missing ? '—' : row.output.toLocaleString()
    tr.cells[4].textContent = price(row.current)
    tr.cells[5].textContent = price(row.suggested)
  }
}

function recommended(role) {
  if (!report) return
  const index = selection(report, role, counts)
  if (Number.isInteger(index)) return report.settings.candidates[index]
}
function renderConfiguration() {
  $('routes').replaceChildren(...roles().map((k) => modelFields(catalog.configuration[k], k)))
  $('configuration').hidden = false
  dirty = false
  updateConfiguration()
}
function updateConfiguration(note = '') {
  const available = report && !$('report').hidden
  $('configuration').classList.toggle('with-picks', available)
  const changed = []
  for (const row of $('routes').children) {
    const role = row.dataset.role,
      pick = recommended(role)
    const different = pick && name(pick) !== name(catalog.configuration[role])
    const cell = row.querySelector('.suggestion')
    cell.textContent = pick ? name(pick) : available ? why(role) : ''
    cell.classList.toggle('no-pick', !pick)
    cell.classList.toggle('different', !!different)
    if (different) changed.push(role)
  }
  project()
  $('save').disabled = saving || !dirty
  $('reset').disabled = saving
  $('apply').hidden = !available
  $('apply').disabled = saving || dirty || grading || !changed.length || !validCounts()
  $('apply').textContent =
    changed.length || !roles().some(recommended) ? 'Apply recommendations' : 'Recommendations applied'
  $('saved').textContent =
    note ||
    (dirty
      ? available
        ? 'Save your edits before applying recommendations.'
        : 'Unsaved changes.'
      : available
        ? 'Only functions with a recommendation will change.'
        : 'Saved mixes keep their original settings.')
}
async function saveConfiguration(data, note) {
  if (saving) return
  saving = true
  updateConfiguration('Saving…')
  $('routes').inert = true
  try {
    const saved = await get('configuration', { configuration: data })
    catalog.configuration = saved.configuration
    remember('modelsChanged', Date.now())
    renderConfiguration()
  } finally {
    saving = false
    $('routes').inert = false
    updateConfiguration()
  }
  updateConfiguration(note)
}

function addModel(candidate) {
  const el = modelFields(candidate)
  const list = $('model-list')
  function updateButtons() {
    for (const btn of list.querySelectorAll('.remove')) btn.disabled = list.children.length === 1
  }
  el.querySelector('button').onclick = () => {
    if (list.children.length > 1) el.remove()
    updateButtons()
  }
  list.appendChild(el)
  updateButtons()
  if (!candidate) el.querySelector('.preset').focus()
}
function starters() {
  const claude = catalog.models.filter((c) => isClaude(c.model))
  const openai = catalog.models.filter((c) => !isClaude(c.model))
  const available = [
    ...(status.connected.OPENAI_API_KEY ? openai.slice(0, 2) : []),
    ...(status.connected.ANTHROPIC_API_KEY
      ? claude.slice(0, status.connected.OPENAI_API_KEY ? 1 : 2)
      : []),
  ]
  return available.length ? available : catalog.models.slice(0, 2)
}
function edit(item) {
  $('history').value = ''
  $('history').title = 'Saved benchmarks'
  if (!status.library.length) {
    view('empty')
    return
  }
  repeat = item?.shared ? item.id : item?.settings?.repeat
  const q = item?.settings || pref('benchmarkModels', {})
  view('setup')
  if (item && status.library.some((d) => d.id === item.code)) $('source').value = item.code
  $('clip-inputs').hidden = !!repeat
  for (const field of $('clip-inputs').querySelectorAll('input,select,button'))
    field.disabled = !!repeat
  if (repeat) {
    const source = catalog.reports.find((r) => r.id === repeat)
    if (!source) throw Error('This comparison changed. Select the shared benchmark again.')
    $('duration').textContent =
      `${source.title} · ${time(source.settings)}. Only the models listed below will run.`
  } else setClip(item?.settings)
  $('model-list').replaceChildren()
  if (item?.shared) addModel()
  else for (const m of q.candidates || starters()) addModel(m)
  $('minimum').value = q.threshold ?? 90
  const amounts = []
  for (const [provider, budget] of [
    ['OpenAI', status.budget],
    ['Claude', catalog.claude_budget],
  ]) {
    if (budget)
      amounts.push(`${provider} $${Math.max(0, budget.limit - budget.estimated).toFixed(2)}`)
  }
  $('allowance').textContent = `Uses API credits. Local allowance left · ${amounts.join(' · ')}`
}

async function submit(e) {
  e.preventDefault()
  const candidates = [...$('model-list').children].map(fieldsValue)
  const threshold = +$('minimum').value
  const q = { ...(repeat ? {} : clip()), candidates, threshold }
  $('run').disabled = true
  try {
    const j = await get(
      repeat ? 'benchmarks/' + repeat + '/repeat' : base(chosen()) + '/benchmark',
      q,
    )
    remember('benchmarkModels', { candidates, threshold })
    await watch(j)
  } finally {
    $('run').disabled = false
  }
}
async function load() {
  ;[status, catalog] = await Promise.all([get('status'), get('benchmarks')])
  status.library = status.library.filter((d) => d.current)
  $('history').innerHTML =
    option('', 'Saved benchmarks') +
    catalog.reports
      .map((r) =>
        option(
          r.id,
          r.shared
            ? `${r.title} · ${time(r.settings)} · ${r.settings.candidates.length} models`
            : `${r.title.length > 26 ? r.title.slice(0, 25).trimEnd() + '…' : r.title} · ${time(r.settings)} · ${new Date(r.created).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`,
        ),
      )
      .join('')
  $('source').innerHTML = status.library.map((d) => option(d.id, d.title)).join('')
  $('voice').innerHTML = status.voices
    .filter((v) => v.ready !== false)
    .map((v) => option(v.id, v.name))
    .join('')
  $('voice').value = 'river'
  if (!dirty && !saving) renderConfiguration()
}
async function watch(j) {
  clearTimeout(poll)
  if (!active(j)) {
    await load()
    if (j.state === 'ready') return openReport(j.report)
    edit(j)
    message(j.label + '. ' + j.detail + ' Run again to reuse completed requests.')
    return
  }
  view('running')
  $('progress').value = j.fraction
  $('step').textContent = j.label
  $('detail').textContent = j.detail
  $('cancel').disabled = j.state === 'stopping'
  $('cancel').onclick = handle(async () => {
    await watch(await get('benchmarks/job/' + j.token + '/stop', {}))
  })
  poll = setTimeout(
    handle(async () => {
      const next = await get('benchmarks/job')
      if (next.token === j.token) await watch(next)
    }),
    1100,
  )
}
function shareNote(note = '') {
  $('share-note').hidden = !note
  $('share-note').textContent = note
}
async function openReport(id) {
  report = await get('benchmarks/' + id)
  setupProjection()
  $('duplicate').hidden = !!report.settings.spans || !!report.shared
  $('repeat').hidden = !(report.can_repeat || report.shared_id)
  $('merge').hidden = !report.video_sha256 || !!report.shared
  $('inspect').open = false
  $('inspect').hidden = !!report.shared
  shareNote(
    report.shared && !report.can_repeat
      ? 'To test more models, prepare the identical video in your library using the same benchmark revision.'
      : '',
  )
  view('report')
  $('history').value = id
  const range =
    time(report.settings) +
    (report.shared
      ? ' · Revision ' + report.revision
      : ' · ' + new Date(report.created).toLocaleString())
  $('history').title = report.title + ' · ' + range
  $('task').innerHTML = visibleRoles()
    .map((k) => option(k, taskName(k)))
    .join('')
  $('task').value =
    visibleRoles().find((k) => report.runs.some((r) => r[k].cases?.length)) || visibleRoles()[0]
  $('result-title').textContent = report.title
  $('export').href = '/api/benchmarks/' + report.id
  const r = report.reference
  $('range').textContent = range
  $('result-title').title = report.video_sha256 || ''
  $('counts').innerHTML = Object.entries({
    phrases: 'phrases',
    slides: 'slides with text',
    fixes: 'corrections',
    short: 'short edits',
    scenes: 'scene edits',
    pairs: 'verification pairs',
    labels: 'labels',
    ...(r.excluded ? { excluded: 'reference edits excluded' } : {}),
  })
    .map(([k, v]) => `<span><b>${r[k]}</b> ${v}</span>`)
    .join(' · ')
  $('warnings').hidden = !r.warning
  $('warnings').textContent = r.warning
  matrix()
  inspect()
}
function matrix() {
  $('threshold').value = report.settings.threshold
  const ms = report.settings.candidates
  const rows = visibleRoles()
    .map((k) => {
      const trials = report.runs.map((run) => run[k])
      const maximum = Math.max(0, ...trials.filter((t) => !t.error).map((t) => t.score ?? 0))
      const heading = report.shared
        ? `<th scope="row">${esc(taskName(k))}</th>`
        : `<th scope="row"><button class="plain">${esc(taskName(k))}</button></th>`
      if (trials.every((t) => !t.total && !t.error))
        return `<tr data-task="${k}">${heading}<td colspan="${ms.length}" class="missing">${esc(emptyReason[k])}</td></tr>`
      const cells = report.runs
        .map((run, i) => {
          const t = run[k]
          const style = scoreStyle(t, maximum)
          const label = t.error
            ? 'Unavailable'
            : t.total
              ? `${style === 'perfect' ? 100 : Math.min(99, Math.round(t.score * 100))}%`
              : '—'
          const detail = t.total ? `${t.hits}/${t.total} · ${money(t.cost)}` : t.reason
          const winner = selection(report, k, counts) === i
          const badge = style === 'perfect' ? 'Perfect' : style === 'highest' ? 'Top score' : ''
          const caption = [badge, winner ? 'Suggested' : '', t.error || t.reason]
            .filter(Boolean)
            .join(' · ')
          return `<td class="${winner ? 'best' : ''}" title="${esc(caption || 'Qualified')}"><span class="score ${style}" aria-label="${esc([label, caption].filter(Boolean).join(' · '))}">${label}</span>${winner ? ' ' + icon('check') : ''}<small>${esc(detail)}</small></td>`
        })
        .join('')
      return `<tr data-task="${k}">${heading}${cells}</tr>`
    })
    .join('')
  $('matrix').innerHTML =
    `<thead><tr><th scope="col">Function</th>${ms.map((m) => `<th scope="col" title="${esc(m.model)}">${esc(shortName(m.model))}<small>${esc(m.effort || 'default')}</small></th>`).join('')}</tr></thead><tbody>${rows}</tbody>`
  $('matrix')
    .querySelectorAll('button')
    .forEach(
      (btn) =>
        (btn.onclick = () => {
          $('task').value = btn.closest('tr').dataset.task
          $('inspect').open = true
          inspect()
          $('inspect').scrollIntoView({ block: 'start' })
        }),
    )
  updateConfiguration()
  const cells = report.runs.flatMap((r) => visibleRoles().map((k) => r[k]))
  if (report.shared) {
    $('cost-note').textContent =
      `Listening ratings informed ${report.listening_votes} pronunciation cases across candidates. Costs estimate fresh candidate calls, excluding baseline and shared reviews. Examples stay on the contributor’s device.`
    return
  }
  const judged = Object.keys(report.judgments).length
  $('cost-note').textContent =
    (judged ? `${judged} listening judgments applied. ` : '') +
    `${cells.reduce((s, t) => s + t.cached, 0)} of ${cells.reduce((s, t) => s + t.calls, 0)} candidate calls reused. Costs estimate a fresh run, excluding baseline and shared reviews. Results reflect the selected material.`
}
function caseID(c) {
  return JSON.stringify([c.clip, c.start, c.label, c.reference])
}
function inspect(selected) {
  stop()
  if (report.shared) return
  const k = $('task').value
  $('matrix')
    .querySelectorAll('tr')
    .forEach((tr) => tr.classList.toggle('active', $('inspect').open && tr.dataset.task === k))
  $('explanation').textContent = explanations[k]
  $('errors').innerHTML = report.runs
    .map((r, i) =>
      r[k].error ? `<p>${esc(name(report.settings.candidates[i]))} · ${esc(r[k].error)}</p>` : '',
    )
    .join('')
  currentCases = [
    ...new Map(report.runs.flatMap((r) => r[k].cases.map((c) => [caseID(c), c]))).values(),
  ]
  $('evidence').hidden = $('point').hidden = $('original').hidden = !currentCases.length
  if (!currentCases.length) {
    $('errors').insertAdjacentHTML(
      'beforeend',
      '<p>' +
        esc(
          report.runs.every((run) => run[k].error)
            ? 'No model completed this function.'
            : emptyReason[k],
        ) +
        '</p>',
    )
    return
  }
  $('point').innerHTML = currentCases
    .map((c, i) =>
      option(
        i,
        (c.start != null ? clock(c.start) + ' · ' : c.clip != null ? clock(c.clip) + ' · ' : '') +
          (c.label || (k === 'verify' ? c.reference + ' · ' : '') + c.source.slice(0, 78)),
      ),
    )
    .join('')
  if (selected != null) $('point').value = selected
  renderCase()
}
function previewButton(key, reference = false) {
  return `<button class="outline hear" data-key="${key}" data-reference="${reference}">Play</button>`
}
function renderCase() {
  stop()
  const k = $('task').value,
    c = currentCases[+$('point').value],
    speech = k === 'context'
  const original = $('original')
  original.hidden = !status.library.some((d) => d.id === report.code) || (speech && !c.example)
  original.onclick = handle(() =>
    play(
      original,
      '/api/lectures/' + report.code + '/media/original',
      Math.max(report.settings.start, (c.example?.[0] ?? c.start) - 0.6),
      Math.min(report.settings.stop, c.example ? c.example[1] + 0.75 : (c.end ?? c.start + 12)),
    ),
  )
  $('source-text').textContent = c.source || c.label
  $('voice-options').hidden = !speech
  const rejected =
    speech &&
    report.runs.some((r) =>
      r.context.cases.some(
        (q) =>
          q.clip === c.clip && q.label === c.label && q.output === c.reference && q.heard === false,
      ),
    )
  $('reference').classList.toggle('disputed', rejected)
  $('reference').innerHTML =
    `<div class="ref-line"><b>${k === 'verify' ? 'Expected verdict' : rejected ? 'Default reference · rejected by ear' : 'Default reference'}</b>${speech ? previewButton(c.key, true) : ''}</div><div class="output">${esc(c.reference)}</div>`
  $('comparisons').innerHTML = report.runs
    .map((run, i) => {
      const r = run[k],
        q = r.cases.find((t) => caseID(t) === caseID(c))
      const ok = q?.heard ?? q?.ok
      const detail = q
        ? q.decision ||
          (k === 'terms'
            ? q.extra
              ? 'Extra change'
              : q.ok
                ? 'Matched'
                : 'Disagreement'
            : q.heard != null
              ? 'By ear'
              : q.missing
                ? 'No reading'
                : 'Spelling estimate')
        : ''
      const rating =
        q && speech
          ? `<div class="tools">${previewButton(q.key)}<select class="rating" data-key="${q.key}" aria-label="Your assessment for ${esc(name(report.settings.candidates[i]))}">${[
              ['', 'Automatic'],
              ['true', 'Sounds right'],
              ['false', 'Sounds wrong'],
            ]
              .map(
                ([s, t]) =>
                  `<option value="${s}" ${s === String(q.heard ?? '') ? 'selected' : ''}>${t}</option>`,
              )
              .join('')}</select></div>`
          : ''
      return `<article class="model-result"><header><b>${esc(name(report.settings.candidates[i]))}</b>${q ? `<span class="${ok ? 'pass' : 'miss'}">${ok ? 'Pass' : 'Miss'} · ${esc(detail)}</span>` : ''}</header><div class="output">${esc(q ? q.output || 'Kept original' : r.error ? 'Unavailable' : 'No substitution')}</div>${rating}</article>`
    })
    .join('')
  for (const btn of document.querySelectorAll('.hear')) {
    btn.disabled = !status.connected.ELEVENLABS_API_KEY
    btn.onclick = handle(() =>
      play(btn, async () =>
        (
          await api('benchmarks/' + report.id + '/listen', {
            voice: $('voice').value,
            key: btn.dataset.key,
            reference: btn.dataset.reference === 'true',
          })
        ).blob(),
      ),
    )
  }
  for (const select of document.querySelectorAll('.rating'))
    select.onchange = handle(() =>
      grade({ key: select.dataset.key, heard: select.value ? select.value === 'true' : null }),
    )
}
let gradeVersion = 0
async function grade(change = {}) {
  if (!$('threshold').reportValidity()) return
  const id = report.id,
    version = ++gradeVersion
  const point = $('point').value,
    task = $('task').value
  grading = true
  updateConfiguration()
  try {
    const fresh = await get('benchmarks/' + id + '/grade', {
      threshold: +$('threshold').value,
      ...change,
    })
    if (report?.id !== id || gradeVersion !== version) return
    if (report.shared_id) fresh.shared_id = report.shared_id
    report = fresh
    matrix()
    inspect($('task').value === task ? point : null)
  } finally {
    if (gradeVersion === version) {
      grading = false
      updateConfiguration()
    }
  }
}
function validCounts() {
  return !report?.workload || !$('usage-table').querySelector('input:invalid')
}
$('minutes').oninput = project
$('usage-table').oninput = (e) => {
  const input = e.target
  if (!input.validity.valid) return updateConfiguration()
  counts[input.closest('tr').dataset.usage] = +input.value
  matrix()
}
$('restore-usage').onclick = () => {
  setupProjection()
  matrix()
}
function configurationEdited() {
  dirty = [...$('routes').children].some((row) => {
    const current = catalog.configuration[row.dataset.role]
    const next = fieldsValue(row)
    return Object.keys(next).some((k) => next[k] !== current[k])
  })
  updateConfiguration()
}
$('configuration').oninput = configurationEdited
$('configuration').onchange = configurationEdited
$('configuration').onsubmit = handle(async (e) => {
  e.preventDefault()
  const data = Object.fromEntries(
    [...$('routes').children].map((row) => [row.dataset.role, fieldsValue(row)]),
  )
  await saveConfiguration(data, 'Saved for new mixes.')
})
$('reset').onclick = handle(() => saveConfiguration({}, 'Default models restored.'))
$('apply').onclick = handle(async () => {
  if (
    !report ||
    dirty ||
    grading ||
    !validCounts() ||
    !$('threshold').reportValidity() ||
    +$('threshold').value !== report.settings.threshold
  )
    return
  const data = { ...catalog.configuration }
  for (const key of roles()) {
    const pick = recommended(key)
    if (pick) data[key] = pick
  }
  await saveConfiguration(data, 'Recommendations saved for new mixes.')
})
$('inspect').ontoggle = () => {
  if (!$('inspect').open) stop()
  $('matrix')
    .querySelectorAll('tr')
    .forEach((tr) =>
      tr.classList.toggle('active', $('inspect').open && tr.dataset.task === $('task').value),
    )
}
$('setup').onsubmit = handle(submit)
$('preview').onclick = handle(() => {
  const q = clip()
  return play($('preview'), '/api/' + base(chosen()) + '/media/original', q.start, q.stop)
})
$('task').onchange = () => inspect()
$('point').onchange = renderCase
$('voice').onchange = stop
$('new').onclick = handle(() => edit())
$('duplicate').onclick = handle(() => edit(report))
$('repeat').onclick = handle(async () =>
  edit(report.shared ? report : await get('benchmarks/' + report.shared_id)),
)
$('merge').onclick = handle(async () => {
  if (grading || report.shared || !report.video_sha256) return
  if (
    !window.confirm(
      'Merge this run into benchmarks/results.json? It will include the video hash, size, clip times, model IDs, prices and aggregate metrics. Check custom model IDs for private names. Nothing is uploaded.',
    )
  )
    return
  const id = report.id
  $('merge').disabled = true
  try {
    const result = await get('benchmarks/' + id + '/merge', {})
    await load()
    if (report?.id !== id) return
    await openReport(result.id)
    shareNote(
      result.changed
        ? 'Merged into benchmarks/results.json. Review the diff before committing it for a pull request.'
        : 'This run is already in benchmarks/results.json.',
    )
  } finally {
    $('merge').disabled = false
  }
})
$('history').onchange = handle(() => ($('history').value ? openReport($('history').value) : edit()))
$('threshold').onchange = handle(() => grade())
$('source').onchange = () => setClip()
$('add-model').onclick = () => addModel()
window.addEventListener('pagehide', stop)
handle(async () => {
  await load()
  const job = catalog.job
  if (job && ['working', 'stopping', 'interrupted', 'stopped', 'error'].includes(job.state))
    return watch(job)
  if (catalog.reports.length) await openReport(catalog.reports[0].id)
  else edit()
})()
