import { $ } from './common.js'
import { defaults, frequencyLabel, depthLabel } from './timing.js'

const definitions = [
  ['frequency', 'Overlay frequency', 'How often the narrator steps in', frequencyLabel],
  ['depth', 'Rewrite depth', 'How much the wording can change', depthLabel],
]

export function mountSliders(target, settings, prefix = '', callback = () => {}) {
  target.innerHTML = definitions
    .map(([key, name, detail]) => {
      const id = prefix + key
      return `<div class="adjust"><div><label class="field-name" for="${id}">${name}</label><output id="${id}-label" for="${id}"></output></div>
      <input type="range" id="${id}" min="0" max="100" step="5" value="${settings[key] ?? defaults[key]}" aria-describedby="${id}-detail">
      <small id="${id}-detail">${detail}</small></div>`
    })
    .join('')
  function sync() {
    for (const [key, , , describe] of definitions) {
      const id = prefix + key,
        el = $(id),
        val = Number(el.value)
      const label = describe(val) + ' · ' + val
      $(id + '-label').textContent = label
      el.setAttribute('aria-valuetext', label)
      el.style.setProperty('--val', val + '%')
    }
    const scene = Number($(prefix + 'depth').value) >= 65
    $(prefix + 'depth-detail').textContent = scene
      ? 'Rebuild whole thoughts between slide changes and pauses.'
      : 'Edit individual phrases. Set 65 or higher for scene rewrites.'
    $(prefix + 'depth').disabled = Number($(prefix + 'frequency').value) === 0
    $(prefix + 'depth')
      .closest('.adjust')
      .classList.toggle('inactive', $(prefix + 'depth').disabled)
  }
  target.oninput = () => {
    sync()
    callback(values(prefix))
  }
  sync()
}
export function values(prefix = '') {
  return Object.fromEntries(definitions.map(([k]) => [k, Number($(prefix + k).value)]))
}
