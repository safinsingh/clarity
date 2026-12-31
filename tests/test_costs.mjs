import { test } from 'node:test'
import assert from 'node:assert/strict'
import { estimate, selection, scoreStyle } from '../ui/costs.js'

const cheap = { model: 'a', input_price: 1, output_price: 2 }
const expensive = { model: 'b', input_price: 2, output_price: 4 }
const saved = { terms: expensive, blocks: expensive }
function fixture() {
  return {
    workload: {
      seconds: 3600,
      rows: {
        terms: { calls: 10, input_tokens: 100000, output_tokens: 50000 },
        planning: { calls: 4, input_tokens: 5000, output_tokens: 3000, cost: 0.5 },
      },
    },
    choices: { terms: 0, blocks: null },
    unused: { blocks: { sample: { calls: 2, input_tokens: 10000, output_tokens: 5000 }, choice: 0 } },
    settings: { candidates: [{ model: 'a' }, expensive] },
  }
}
test('lecture projections scale fixed and configurable stages once', () => {
  const r = fixture()
  const half = estimate(r, {}, 30, saved, [cheap])
  assert.equal(half.current, 0.45)
  assert.equal(half.suggested, 0.35)
  assert.deepEqual(half.totals, [0.35, 0.45])
  assert.equal(half.rows.terms.input, 100000)
  assert.equal(half.rows.planning.current, 0.25)
  assert.equal(half.rows.blocks.current, 0)
  assert.equal(estimate(r, {}, 120, saved, [cheap]).current, 1.8)
})
test('adjusting the reference call counts updates volumes and recommendations without mutation', () => {
  const r = fixture()
  assert.equal(selection(r, 'blocks', {}), null)
  assert.equal(selection(r, 'blocks', { blocks: 4 }), 0)
  assert.equal(selection(r, 'terms', { terms: 0 }), null)
  const x = estimate(r, { terms: 0, planning: 0, blocks: 4 }, 60, saved, [cheap])
  assert.equal(x.current, 0.08)
  assert.equal(x.suggested, 0.04)
  assert.equal(x.rows.blocks.input, 20000)
  assert.equal(x.rows.blocks.output, 10000)
  assert.deepEqual(r, fixture())
})
test('unknown receipts cannot make a subtotal look like a complete projection', () => {
  const r = fixture()
  r.workload.rows.planning.missing = 1
  const x = estimate(r, {}, 60, saved, [cheap])
  assert.equal(x.current, null)
  assert.equal(x.suggested, null)
  assert.deepEqual(x.totals, [null, null])
  assert.equal(x.rows.terms.current, 0.4)
})
test('perfect, tied highest and unscored are independent of price and rounding', () => {
  const trial = (n, d) => ({ hits: n, total: d, score: n / d })
  assert.equal(scoreStyle(trial(5, 5), 1), 'perfect')
  assert.equal(scoreStyle(trial(999, 1000), 0.999), 'highest')
  assert.equal(scoreStyle(trial(2, 4), 0.5), 'highest')
  assert.equal(scoreStyle(trial(1, 2), 0.5), 'highest')
  assert.equal(scoreStyle(trial(3, 4), 1), '')
  assert.equal(scoreStyle(trial(0, 4), 0), '')
  assert.equal(scoreStyle(trial(0, 0), 0), '')
  assert.equal(scoreStyle({ ...trial(1, 1), error: 'failed' }, 1), '')
})
