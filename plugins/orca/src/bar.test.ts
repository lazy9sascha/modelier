import { assert, test } from 'orca/testing'
import { barItem } from './bar.ts'
import { output } from './fixture.ts'
import type { Cell, State, Status } from './protocol.ts'
import { parseStatus } from './status.ts'

const data = parseStatus(JSON.stringify(output))
const state = (change: Partial<Cell>, pools = data.pools): State => ({
  data: { ...data, pools, cells: [{ ...data.cells[0], ...change }] } satisfies Status,
  leaders: null,
  readAt: 0,
  error: null,
  loading: false
})
const rejected = (reason: string) => [
  { route: 'cafe/grand', agent: 'cafe-cli', model: 'cafe-grand', reason }
]

test('shows the model of standard/coding', () => {
  const item = barItem(state({ rejected: [] }))
  assert.equal(item.text, 'bistro-petit')
  assert.equal(item.tone, 'neutral')
  assert.match(item.tooltip, /effort high/)
})

test('warns without a primary route or without the cell', () => {
  assert.equal(barItem(state({ primary: null, rejected: [] })).tone, 'warning')
  assert.equal(barItem(state({ primary: null })).text, 'No route')
  assert.equal(barItem(state({ domain: 'review', rejected: [] })).tone, 'warning')
})

test('warns when a pool of the cell is RED', () => {
  for (const reason of ['pool_RED', 'overflow_not_permitted', 'vetoed_by_cafe']) {
    assert.equal(barItem(state({ rejected: rejected(reason) })).tone, 'warning', reason)
  }
  const selected = { ...data.cells[0].primary!, grade: 'RED' }
  assert.equal(barItem(state({ primary: selected, rejected: [] })).tone, 'warning')

  const limited = rejected('limited_by_cellar')
  const cellar = (grade: string) => [
    { pool: 'cellar', grade, expiring: false, unmetered: false, windows: [] }
  ]
  assert.equal(barItem(state({ rejected: limited }, cellar('RED'))).tone, 'warning')
  assert.equal(barItem(state({ rejected: limited }, cellar('UNKNOWN'))).tone, 'neutral')
  assert.equal(barItem(state({ rejected: rejected('pool_UNKNOWN') })).tone, 'neutral')
})

test('keeps the last model after a failed read, and keeps the text short', () => {
  const failed = { ...state({ rejected: [] }), error: { kind: 'failed' as const, message: 'x' } }
  assert.match(barItem(failed).tooltip, /^Old data: the last read failed\./)
  const long = { ...data.cells[0].primary!, model: 'm'.repeat(300) }
  const item = barItem(state({ primary: long }))
  assert.ok(item.text.length <= 64)
  assert.ok(item.tooltip.length <= 256)
})

test('uses standard/* only when the policy has no standard/coding cell', () => {
  const [coding] = data.cells
  const fallback = {
    ...coding,
    domain: '*',
    primary: { ...coding.primary!, model: 'bistro-grand' },
    rejected: []
  }
  const item = (cells: Cell[]) => barItem({ ...state({}), data: { ...data, cells } })

  assert.equal(item([fallback]).text, 'bistro-grand')
  assert.equal(item([fallback]).tone, 'neutral')
  // An explicit cell has priority, also without a route.
  assert.equal(item([fallback, { ...coding, primary: null }]).text, 'No route')
  assert.equal(item([fallback, { ...coding, rejected: [] }]).text, 'bistro-petit')
})

test('gives the reason for a warning in the tooltip, after the text about old data', () => {
  const cell = 'modelier standard/coding\\. '
  const starts = (change: Partial<Cell>, text: string) =>
    assert.match(barItem(state(change)).tooltip, new RegExp(`^${cell}${text}`))
  starts({}, 'cafe/grand: The pool is RED\\.')
  starts({ primary: null }, 'No route is available\\. cafe/grand')
  starts({ domain: 'review' }, 'The policy has no cell')

  const failed = { ...state({}), error: { kind: 'failed' as const, message: 'x' } }
  assert.match(barItem(failed).tooltip, /^Old data: the last read failed\. modelier .* cafe\/grand: /)
  const long = { ...data.cells[0].primary!, model: 'm'.repeat(300) }
  assert.match(barItem(state({ primary: long })).tooltip, /The pool is RED/)
})

test('names the cell that the data has, before the names of routes and models', () => {
  const fallback = barItem(state({ domain: '*', rejected: [] })).tooltip
  assert.match(fallback, /^modelier standard\/\*\. Model: bistro-petit, effort high\./)
  assert.ok(!fallback.includes('standard/coding'))

  const route = 'r'.repeat(256)
  const long = barItem(state({ domain: '*', rejected: [{ ...rejected('pool_RED')[0], route }] }))
  assert.match(long.tooltip, /^modelier standard\/\*\. rrr/)
})
