import { $, esc, pref, remember } from './common.js'
import { icon } from './icons.js'

export function styleSettings({ profile, style_notes = '', voice_cues = {} }) {
  return { profile, style_notes, voice_cues }
}

export const isCustomized = (s) => Boolean(s.style_notes || Object.keys(s.voice_cues || {}).length)

// Each mix snapshots its style. Drafts stay separate as the listener switches cards.
export function mountStyleEditor({ profiles, cueOptions, cueLabels }, saved, initial, onChange) {
  const panel = $('style-editor')
  const key = (id) => 'style.' + id
  const drafts = new Map(profiles.map((p) => [p.id, pref(key(p.id), {})]))
  if (saved) drafts.set(saved.profile, styleSettings(saved))
  let selected = profiles.find((p) => p.id === initial) || profiles[0]
  const roles = Object.keys(cueLabels)
  panel.innerHTML = `<div class="voice-label">
    <span class="field-name" id="style-label">Teaching style</span>
    <button type="button" id="edit-style" aria-expanded="false" aria-controls="style-fields">Edit style</button>
    </div>
    <div class="grid3" role="radiogroup" aria-labelledby="style-label">
    ${profiles
      .map(
        (p) => `<label class="choice">
      <input type="radio" name="profile" value="${esc(p.id)}" ${p === selected ? 'checked' : ''}>
      <b>${esc(p.name)}</b>${icon('check')}<span>${esc(p.detail)}</span>
    </label>`,
      )
      .join('')}</div>
    <div id="style-fields" hidden>
      <label for="style-notes" class="field-name">Phrasing and cadence</label>
      <textarea id="style-notes" rows="5" maxlength="1200" placeholder="Use the original style"></textarea>
      <details id="cue-details">
        <summary>Voice cues ${icon('down')}</summary>
        <p class="description">Guide the opening and up to two shifts within a thought. Choose Natural to leave a moment to the voice.</p>
        <div class="cue-grid">${roles
          .map(
            (role) => `<label>${esc(cueLabels[role])}
          <select id="cue-${role}">${cueOptions.map((c) => `<option value="${esc(c)}">${c === 'natural' ? 'Natural' : '[' + esc(c) + ']'}</option>`).join('')}</select>
        </label>`,
          )
          .join('')}</div>
      </details>
      <div class="style-actions">
        <button id="reset-style" class="plain" type="button">Restore preset</button>
        <button id="save-style" type="button" class="outline">Save style</button>
      </div>
    </div>`
  const description = $('style-notes')
  const edit = $('edit-style')
  const fields = $('style-fields')
  const value = () => {
    const notes = description.value.trim()
    const cues = {}
    for (const role of roles) {
      const chosen = $('cue-' + role).value
      if (chosen !== selected.cues[role]) cues[role] = chosen
    }
    return styleSettings({
      profile: selected.id,
      style_notes: notes.replace(/\s+/g, ' ') === selected.notes ? '' : notes,
      voice_cues: cues,
    })
  }
  function label() {
    edit.textContent = fields.hidden
      ? isCustomized(value())
        ? 'Edit style · Custom'
        : 'Edit style'
      : 'Close editor'
    edit.setAttribute('aria-expanded', !fields.hidden)
  }
  function fill(draft) {
    description.value = draft.style_notes || selected.notes
    for (const role of roles) {
      const cue = draft.voice_cues?.[role]
      $('cue-' + role).value = cueOptions.includes(cue) ? cue : selected.cues[role]
    }
    label()
  }
  function rememberCurrent() {
    remember(key(selected.id), value())
  }
  panel.oninput = (event) => {
    if (event.target.name === 'profile') {
      drafts.set(selected.id, value())
      selected = profiles.find((p) => p.id === event.target.value)
      fill(drafts.get(selected.id))
    }
    onChange()
  }
  edit.onclick = () => {
    fields.hidden = !fields.hidden
    label()
    if (!fields.hidden) description.focus()
  }
  $('reset-style').onclick = () => {
    fill({})
    onChange()
  }
  $('save-style').onclick = () => {
    rememberCurrent()
    fields.hidden = true
    label()
    edit.focus()
  }
  fill(drafts.get(selected.id))
  return { value, rememberCurrent }
}
