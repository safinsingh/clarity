// A small set of hand-drawn, monochrome player controls.
const paths = {
  panel: 'M4 4h16q1 0 1 1v14q0 1-1 1H4q-1 0-1-1V5q0-1 1-1ZM14 4v16M17 8h1m-1 4h1m-1 4h1',
  highlight: 'M4 4h4M4 4v16m0 0h4M20 4h-4m4 0v16m0 0h-4M9 9v6m3-8v10m3-8v6',
  start: 'M6 5v14M19 12H10m4-4-4 4 4 4',
  end: 'M18 5v14M5 12h9m-4-4 4 4-4 4',
  library: 'M4 4v16M8 4v16m4-14v14m4-16 5 15',
  code: 'm7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
  plus: 'M5 12h14M12 5v14',
  keys: 'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2Zm2 4h.2M10 9h.2M14 9h.2M18 9h.2M6 12h.2M10 12h.2M14 12h.2M18 12h.2M8 15h8',
  sliders:
    'M3 7h4m5 0h9M3 17h9m5 0h4M7 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0m5 10a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  close: 'M6 6l12 12M6 18 18 6',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  upload: 'M12 16V3m-5 5 5-5 5 5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  play: 'M6.5 4.7q0-1.5 1.5-.75l12 7q1.6 1 0 2l-12 7q-1.5.8-1.5-.75Z',
  pause: 'M6 5h3.5v14H6zM14.5 5H18v14h-3.5z',
  back: 'M4 4v5h5M4 9a9 9 0 1 1-.6 6',
  forward: 'M20 4v5h-5m5 0a9 9 0 1 0 .6 6',
  repeat: 'M3.5 4v6h6M4 9a8.5 8.5 0 1 1 1.5 9M12 8v5l3 1.5',
  sound: 'M3 9h4l5-4v14l-5-4H3zM16 9q3 3 0 6m3-9q5 6 0 12',
  muted: 'M3 9h4l5-4v14l-5-4H3zM16 9l6 6m0-6-6 6',
  cc: 'M5 5h14q2 0 2 2v10q0 2-2 2H5q-2 0-2-2V7q0-2 2-2Zm5 5a2.4 2.4 0 1 0 0 4m7-4a2.4 2.4 0 1 0 0 4',
  expand: 'M9 4H4v5m11-5h5v5M9 20H4v-5m11 5h5v-5',
  shrink: 'M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5',
  wave: 'M3 10v4m4.5-8v12M12 3v18m4.5-14v10m4.5-7v4',
  next: 'M6 5.5 16 12 6 18.5zM19 5v14',
  split: 'M4 4h16v16H4zM12 4v16',
  target:
    'M3.5 12a8.5 8.5 0 1 0 17 0 8.5 8.5 0 1 0-17 0M12 1v4m0 14v4M1 12h4m14 0h4M10 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
  search: 'M4 10.5a6.5 6.5 0 1 0 13 0 6.5 6.5 0 1 0-13 0M15.5 15.5 21 21',
  laptop: 'M4 17V6q0-2 2-2h12q2 0 2 2v11M2 17h20l-2 3H4z',
  check: 'M4 12l5 5L20 6',
  shield: 'M12 2 4 5v6q0 6 8 11 8-5 8-11V5zM9 12l2 2 4-5',
  link: 'M10 14a5 5 0 0 1 0-7l3-3a5 5 0 0 1 7 7l-2 2M14 10a5 5 0 0 1 0 7l-3 3a5 5 0 0 1-7-7l2-2',
  external: 'M14 4h6v6m0-6-10 10M10 5H6q-2 0-2 2v11q0 2 2 2h11q2 0 2-2v-4',
  alert: 'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 7v6m0 3v.1',
  text: 'M4 6h16M4 10h13M4 14h16M4 18h9',
  folder: 'M3 6q0-2 2-2h5l2.5 3H19q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z',
  clock: 'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M12 6v6l4 2',
  mic: 'M9 6a3 3 0 1 1 6 0v5a3 3 0 1 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v3M9 21h6',
}
export function icon(name) {
  const solid = ['play', 'pause'].includes(name)
  return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" stroke-width="${solid ? 1 : 1.75}" stroke-linecap="round" stroke-linejoin="round" fill="${solid ? 'currentColor' : 'none'}"><path d="${paths[name] || ''}"/>${['back', 'forward'].includes(name) ? '<text x="12" y="16" stroke="none" font-weight="650" font-size="9" text-anchor="middle" fill="currentColor">10</text>' : ''}</svg>`
}
document.querySelectorAll('i[data-icon]').forEach((el) => (el.outerHTML = icon(el.dataset.icon)))
