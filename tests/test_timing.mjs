import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  crossedSkip,
  mixRate,
  remap,
  safeSkipPoints,
  previewEdit,
  parseTime,
  precise,
  snap,
  union,
  matchesMix,
  depthLabel,
  frequencyLabel,
} from '../ui/timing.js'

const changed = { status: 'changed', start: 10, end: 25, audio: { spoken: 10 }, id: 0 }
const other = { status: 'kept', start: 26, end: 32, id: 1 }
const lecture = { rows: [changed, other], cuts: [{ time: 25.1 }], duration: 60, video: true }

test('mapped presentation keeps the original scrubber and all pauses reversible', () => {
  const sync = [
    [2, 2],
    [12, 10],
    [14, 12],
    [18, 15.5],
    [18, 15.5],
    [23, 20],
  ]
  assert.equal(remap(sync, 1), 1)
  assert.equal(remap(sync, 7), 6)
  assert.equal(remap(sync, 13.7), 11.7)
  assert.equal(remap(sync, 18), 15.5)
  assert.equal(remap(sync, 25), 22)
  assert.equal(remap(undefined, 3.1, true), 3.1)
  for (let i = 0; i <= 275; i++) {
    const t = i / 10
    assert.ok(Math.abs(remap(sync, remap(sync, t), true) - t) < 1e-9)
  }
})

test('only legacy edits get a rate correction and only during the actual speech', () => {
  const row = { ...changed, legacyRate: 1.2, speechEnd: 20 }
  assert.equal(mixRate(1.5, row, 9.9), 1.5)
  assert.equal(mixRate(1.25, row, 10), 1.5)
  assert.equal(mixRate(1.25, row, 19.9), 1.5)
  assert.equal(mixRate(1.5, row, 20), 1.5)
  assert.equal(mixRate(1.5, changed, 10), 1.5)
  assert.equal(mixRate(1.5, other, 29), 1.5)
  assert.equal(mixRate(1.5, null, 0), 1.5)
})

test('preview the current approved edit, then the next or last available one', () => {
  const next = { ...changed, start: 33, end: 48, id: 2 }
  const rows = [changed, other, next]
  assert.equal(previewEdit(rows, 0), changed)
  assert.equal(previewEdit(rows, 24.999), changed)
  assert.equal(previewEdit(rows, 25), next)
  assert.equal(previewEdit(rows, 60), next)
  assert.equal(previewEdit([other], 5), undefined)
})

test('skip only leftover time after the shorter reading', () => {
  const points = safeSkipPoints(lecture)
  assert.deepEqual(points, [{ start: 20.16, to: 25.1, id: 0 }])
  assert.equal(crossedSkip(points, 19.99, 20.12), null)
  assert.equal(crossedSkip(points, 20.12, 20.2).to, 25.1)
  assert.equal(crossedSkip(points, 20.2, 20.25), null)
  assert.equal(crossedSkip(points, 0, 20.25), null)
  assert.equal(crossedSkip(points, null, 20.25), null)
  assert.equal(crossedSkip(points, 25.2, 20.25), null)
})

test('no skip without an eligible change, saved time, or clear path', () => {
  for (const overrides of [
    { cuts: [] },
    { video: false },
    { cuts: [{ time: 18 }, { time: 25.1 }] },
    { cuts: [{ time: 26.01 }] },
    { cuts: [{ time: 26.04 }], rows: [changed, { ...other, reason: 'event' }] },
    { rows: [{ ...changed, status: 'protected' }] },
    { rows: [{ ...changed, audio: { spoken: 14.9 } }] },
    { rows: [{ ...changed, audio: undefined }] },
    { rows: [{ ...changed, audio: { spoken: 14.6 } }] },
  ])
    assert.deepEqual(safeSkipPoints({ ...lecture, ...overrides }), [])
})

test('real lecture boundary stays anchored to the first transition', () => {
  const points = safeSkipPoints({
    video: true,
    rows: [
      { ...changed, id: 49, start: 314.52, end: 325.44, audio: { spoken: 9.499 } },
      { ...other, id: 50, start: 327.2 },
    ],
    cuts: [{ time: 326.2 }, { time: 330 }],
    duration: 4254,
  })
  assert.equal(crossedSkip(points, 324.1, 324.3).to, 326.2)
})

test('range times are precise to the millisecond and reject invalid fields', () => {
  for (const t of [0, 0.009, 2.09, 12.08, 24.04, 60, 125.999, 3600.005, 3969.79, 36000])
    assert.equal(parseTime(precise(t)), t)
  for (const s of ['1:60', '1:61:00', '-1', '1.2:01', '1::05', '', ':1', 'bad', '0.1234', '9:2:3:4'])
    assert.ok(Number.isNaN(parseTime(s)), s)
  assert.equal(parseTime(' 75.3 '), 75.3)
  assert.equal(parseTime('61:11.03'), 3671.03)
})

test('multiple highlights merge overlaps and touching ranges only', () => {
  const spans = [
    [10, 17],
    [1, 2],
    [15, 19],
    [2, 5],
    [5, 5.25],
    [20, 21],
  ]
  assert.deepEqual(union(spans), [
    [1, 5.25],
    [10, 19],
    [20, 21],
  ])
  assert.deepEqual(spans[0], [10, 17])
  assert.deepEqual(snap(lecture.rows, [22, 27]), [10, 32])
  assert.deepEqual(snap(lecture.rows, [25, 26]), [25, 26])
})

test('saved full versions match conservative defaults but never a range or failed job', () => {
  const current = {
    paceRevision: 1,
    terminologyRevision: 1,
    settings: {
      profile: 'wright',
      voice: 'river',
      expressive: true,
      explicit: false,
      start: 0,
      stop: 0,
    },
  }
  const opts = { ...current.settings, frequency: 30, depth: 50 }
  assert.equal(matchesMix(current, opts), true)
  assert.equal(matchesMix({ ...current, paceRevision: undefined }, opts), false)
  assert.equal(matchesMix({ settings: { ...opts, expressive: false } }, opts), false)
  assert.equal(matchesMix({ ...current, warnings: 1 }, opts), false)
  assert.equal(matchesMix({ settings: { ...opts, parent: '123' } }, opts), false)
  for (const changes of [
    { frequency: 90 },
    { depth: 20 },
    { explicit: true },
    { expressive: false },
    { stop: 15 },
    { voice: 'alice' },
  ])
    assert.equal(matchesMix(current, { ...opts, ...changes }), false)
  assert.equal(frequencyLabel(0), 'Original only')
  assert.equal(frequencyLabel(30), 'Selective')
  assert.equal(depthLabel(50), 'Natural')
})

import { resolveNote } from '../ui/timing.js'
test('an unverified explanation never contradicts a verified rephrasing', () => {
  const fallback = {
    start: 10,
    end: 25,
    heading: 'Original kept',
    status: 'uncertain',
    explanation: '',
  }
  const reading = { ...changed, text: 'We can use the cache to avoid that wait.' }
  const note = resolveNote(fallback, [reading, other])
  assert.equal(note.heading, 'Clarified wording')
  assert.equal(note.explanation, reading.text)
  assert.equal(note.changes, 1)
  assert.equal(resolveNote(fallback, [other]).heading, 'Original kept')
  assert.equal(
    resolveNote({ ...fallback, status: 'clear', explanation: 'A verified explanation.' }, [reading])
      .explanation,
    'A verified explanation.',
  )
})

import { watchRoute } from '../ui/timing.js'
test('direct comparison links carry a version and a precise playhead', () => {
  assert.deepEqual(watchRoute('#watch/abcDE_fg123?mix=0123456789abcdef&at=255.04'), {
    code: 'abcDE_fg123',
    version: '0123456789abcdef',
    at: 255.04,
  })
  assert.equal(watchRoute('#watch/abcDE_fg123?at=0').at, 0)
  assert.equal(watchRoute('#watch/abcDE_fg123?mix=../../x').version, '')
  assert.equal(watchRoute('#watch/abcDE_fg123?at=garbage').at, null)
  assert.equal(watchRoute('#watch/abcDE_fg123?track=original&at=4.25').track, 'original')
  assert.equal(watchRoute('#watch/abcDE_fg123?track=mix').track, 'mix')
  assert.equal(watchRoute('#watch/abcDE_fg123?track=unknown').track, undefined)
  assert.equal(watchRoute('#library'), null)
})

import { wholeSlide } from '../ui/timing.js'
test('rebuilds a 70/70 phrase preset once and keeps the scene version distinct', () => {
  const settings = { depth: 70, frequency: 70, manual: false, expressive: true }
  assert.equal(matchesMix({ settings }, settings), false)
  assert.equal(matchesMix({ settings, sceneRevision: 1 }, settings), false)
  assert.equal(
    matchesMix({ settings, sceneRevision: 1, paceRevision: 1, terminologyRevision: 1 }, settings),
    true,
  )
  const manual = { ...settings, manual: true }
  assert.equal(matchesMix({ settings: manual }, manual), true)
  assert.equal(depthLabel(65), 'Scene rewrite')
  assert.equal(depthLabel(95), 'Deep scene rewrite')
})
test('whole slide starts at the cut and never absorbs the next frame', () => {
  const data = {
    views: [
      { start: 739.8, stop: 802.2 },
      { start: 802.2, stop: 881 },
    ],
    duration: 880.5,
  }
  assert.deepEqual(wholeSlide(data, 741.036), [739.8, 802.2])
  assert.deepEqual(wholeSlide(data, 802.2), [802.2, 880.5])
  assert.equal(wholeSlide(data, 15), null)
  assert.equal(wholeSlide({}, 70), null)
})

test('auto-skip protects time after a question', () => {
  for (const q of ['Which way does the data go?', 'The manager asks “Are you done?”']) {
    assert.deepEqual(safeSkipPoints({ ...lecture, rows: [{ ...changed, text: q }, other] }), [])
  }
  assert.equal(
    safeSkipPoints({
      ...lecture,
      rows: [{ ...changed, text: 'What changes? The direction.' }, other],
    }).length,
    1,
  )
  assert.equal(depthLabel(64), 'Natural')
})

test('changing or restoring style directions selects only the right mix', () => {
  const settings = { profile: 'hug', depth: 70, frequency: 70, manual: false, voice: 'river' }
  const saved = {
    settings: { ...settings, expressive: true },
    sceneRevision: 1,
    paceRevision: 1,
    terminologyRevision: 1,
  }
  const changed = {
    ...settings,
    style_notes: 'Emphasize the contrast.',
    voice_cues: { opening: 'softly', pivot: 'briskly' },
  }
  const edited = { ...saved, settings: { ...changed, expressive: true } }
  assert.equal(matchesMix(saved, { ...settings, style_notes: '', voice_cues: {} }), true)
  assert.equal(matchesMix(edited, settings), false)
  assert.equal(matchesMix(saved, changed), false)
  assert.equal(
    matchesMix(edited, { ...changed, voice_cues: { pivot: 'briskly', opening: 'softly' } }),
    true,
  )
  assert.equal(matchesMix(edited, { ...changed, style_notes: '' }), false)
  assert.equal(matchesMix(edited, { ...changed, voice_cues: { opening: 'briskly' } }), false)
  assert.equal(
    matchesMix({ ...saved, settings: { ...saved.settings, explicit: true } }, settings),
    false,
  )
})

test('saved narration matches the selected models and skips legacy experiments', () => {
  const settings = { manual: false, frequency: 70, depth: 50 }
  const v = { settings: { ...settings, expressive: true }, paceRevision: 1, terminologyRevision: 1 }
  const custom = { ...settings, model_config_id: 'a1b2c3' }
  assert.equal(matchesMix(v, settings), true)
  assert.equal(matchesMix(v, { ...settings, model_config_id: '' }), true)
  assert.equal(matchesMix(v, custom), false)
  v.settings.model_config_id = 'a1b2c3'
  assert.equal(matchesMix(v, custom), true)
  assert.equal(matchesMix(v, settings), false)
  assert.equal(matchesMix(v, { ...custom, model_config_id: 'c4d5e6' }), false)
  delete v.settings.model_config_id
  v.settings.adaptive_terms = true
  assert.equal(matchesMix(v, settings), false)
})

test('transcript imports and original-only mixes do not depend on model configuration', () => {
  for (const settings of [
    { manual: true, frequency: 70 },
    { manual: false, frequency: 0 },
  ]) {
    const v = { settings: { ...settings, expressive: true } }
    assert.equal(matchesMix(v, { ...settings, model_config_id: 'custom' }), true)
  }
})
