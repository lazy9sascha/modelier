import { afterEach, assert, hostError, mockHost, mount, test, type TestPanel } from 'orca/testing'
import { output } from './fixture.ts'
import * as module from './panel.tsx'
import type { State } from './protocol.ts'
import { LIMITS, parseStatus } from './status.ts'

const data = parseStatus(JSON.stringify(output))
const good: State = { data, readAt: Date.now(), error: null, loading: false }

let panel: TestPanel | undefined
afterEach(() => panel?.unmount())

async function open(requests: Record<string, unknown>): Promise<TestPanel> {
  panel = await mount(module, { host: mockHost({ requests }) })
  return panel
}

const text = (view: TestPanel): string => JSON.stringify(view.tree())

/** The key of the row that has the cells of one tier, route and effort. */
const rowKey = (tier: string, route?: string, effort?: string | null) =>
  JSON.stringify([tier, route, effort])
const coding = rowKey('standard', 'bistro/petit', 'high')

function assertClean(view: TestPanel): void {
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.warnings, [])
  assert.deepEqual(view.refusals, [])
}

test('shows the pools and the cells, and the other routes of a selected cell', async () => {
  const view = await open({ 'status.get': good })
  assert.deepEqual(view.rowsOf({ label: 'Pools' }), ['bistro/weekly'])
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), [coding])
  assert.match(text(view), /17% weekly/)
  assert.ok(!text(view).includes('cafe/grand'))

  await view.selectRows({ label: 'Tasks' }, [coding])
  assert.match(text(view), /cafe\/grand · The pool is RED\./)
  assert.match(text(view), /Alternatives/)
  assert.match(text(view), /bistro\/petit · effort high · GREEN · 5h 8%, weekly 17%/)
  assertClean(view)
})

test('shows a cell without a route and a pool without windows', async () => {
  const none = {
    ...data,
    pools: [{ pool: 'grocer', grade: 'GREEN', unmetered: true, windows: [] }],
    cells: [{ ...data.cells[0], primary: null }]
  }
  const view = await open({ 'status.get': { ...good, data: none } })
  assert.match(text(view), /no route/)
  assert.match(text(view), /unmetered/)
  await view.selectRows({ label: 'Tasks' }, [rowKey('standard')])
  assert.match(text(view), /No route is available\./)
  assertClean(view)
})

test('shows a pool whose name looks like the window of a different pool', async () => {
  const pools = [
    ...data.pools,
    { pool: 'bistro/weekly', grade: 'GREEN', expiring: false, unmetered: true, windows: [] }
  ]
  const view = await open({ 'status.get': { ...good, data: { ...data, pools } } })
  assert.deepEqual(view.rowsOf({ label: 'Pools' }), ['bistro/weekly', 'bistro/weekly/'])
  assertClean(view)
})

test('reads again on the button and when the worker says that the data changed', async () => {
  let state: State = good
  let reads = 0
  const view = await open({
    'status.get': () => state,
    'status.read': () => {
      reads += 1
      return { ...state, loading: true }
    }
  })
  await view.press({ text: 'Read again' })
  assert.equal(reads, 1)
  assert.match(text(view), /Reading/)

  state = { ...good, error: { kind: 'timeout', message: 'modelier did not answer in 60 seconds.' } }
  await view.post('status.changed', {})
  assert.match(text(view), /did not answer in 60 seconds/)
  assert.match(text(view), /Old data, read/)
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), [coding])
  assertClean(view)
})

test('tells how to install modelier and to set its path', async () => {
  const error = { kind: 'not_found' as const, message: 'The modelier command was not found.' }
  const view = await open({ 'status.get': { data: null, readAt: null, error, loading: false } })
  assert.match(text(view), /pip install \./)
  assert.match(text(view), /command -v modelier/)
  assert.match(text(view), /setting \\"modelier command\\"/)
  assertClean(view)
})

test('says when the worker does not answer', async () => {
  const view = await open({
    'status.get': () => {
      throw hostError('unavailable')
    }
  })
  assert.match(text(view), /did not answer/)
  assert.deepEqual(view.errors, [])
})

const button = (view: TestPanel) => view.find({ role: 'button', text: 'Read again' })

test('frees the button and keeps the old data after the worker fails to answer', async () => {
  let gets = 0
  let reads = 0
  const view = await open({
    'status.get': () => {
      gets += 1
      if (gets > 1) throw hostError('too_large')
      return good
    },
    'status.read': () => {
      reads += 1
      return { ...good, loading: true }
    }
  })
  await view.press({ text: 'Read again' })
  await view.post('status.changed', {})
  assert.ok(!text(view).includes('Reading'))
  assert.match(text(view), /Old data, read /)
  assert.match(text(view), /did not answer/)
  assert.ok(!JSON.stringify(button(view)).includes('"disabled":true'))
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), [coding])

  await view.press({ text: 'Read again' })
  assert.equal(reads, 2)
  assert.deepEqual(view.errors, [])
})

const numbered = <T,>(count: number, make: (number: number) => T): T[] =>
  Array.from({ length: count }, (_, index) => make(index + 1))

/** A text of the largest permitted length that starts with its number. */
const longest = (number: number) => `${number}-`.padEnd(LIMITS.text, 'a')

/** The object of `modelier status` with each list and each text at its limit. */
function atLimits() {
  const [cell] = output.cells
  const route = (i: number) => ({
    ...cell.primary,
    route: longest(i),
    agent: longest(i),
    model: longest(i),
    effort: longest(i),
    vendor: longest(i),
    pool: longest(i),
    grade: 'UNKNOWN',
    reason: longest(i)
  })
  // One pool has all windows, so that the others each add one more table row.
  const pools = numbered(LIMITS.pools, (i) => ({
    ...output.pools[0],
    pool: longest(i),
    grade: 'UNKNOWN',
    expiring: true,
    windows: numbered(i === 1 ? LIMITS.windows : 0, (j) => ({
      window: longest(j),
      used_pct: 100,
      resets_at: '2030-01-06T00:00:00Z'
    }))
  }))
  // Only the first cell has full lists: all cells with them are above the 1 MiB of the reader.
  const cells = numbered(LIMITS.cells, (i) => ({
    tier: longest(i),
    domain: longest(i),
    warnings: numbered(i === 1 ? LIMITS.warnings : 0, longest),
    primary: route(i),
    alternatives: numbered(i === 1 ? LIMITS.routes : 0, route),
    rejected: numbered(i === 1 ? LIMITS.routes : 0, (j) => ({
      route: longest(j),
      agent: longest(j),
      model: longest(j),
      reason: `vetoed_by_${longest(j)}`.slice(0, LIMITS.text)
    }))
  }))
  const problems = numbered(LIMITS.problems, (i) => ({ pool: longest(i), reason: longest(i) }))
  return { ...output, pools, cells, usage_problems: problems }
}

test('draws data at all limits, with a selected cell', async () => {
  const raw = JSON.stringify(atLimits())
  assert.ok(Buffer.byteLength(raw) < 1024 * 1024, 'the reader takes this output')
  const full = parseStatus(raw)
  const error = { kind: 'failed' as const, message: 'modelier stopped with exit code 2.' }
  const view = await open({ 'status.get': { ...good, data: full, error } })
  assertClean(view)
  assert.equal(view.rowsOf({ label: 'Pools' }).length, LIMITS.windows + LIMITS.pools - 1)
  assert.equal(view.rowsOf({ label: 'Tasks' }).length, LIMITS.cells)

  await view.selectRows({ label: 'Tasks' }, view.rowsOf({ label: 'Tasks' }).slice(0, 1))
  assertClean(view)
  assert.ok(view.find({ label: 'Alternatives' }))
  assert.ok(view.find({ label: 'Rejected' }))
})

test('draws all domains of one row, with a selected domain', async () => {
  const full = parseStatus(JSON.stringify(atLimits()))
  // The cell with the full lists goes last, so the row has all of them.
  const cells = full.cells.map((cell) => ({
    ...cell,
    tier: full.cells[0].tier,
    primary: full.cells[0].primary
  }))
  const view = await open({ 'status.get': { ...good, data: { ...full, cells } } })
  const rows = view.rowsOf({ label: 'Tasks' })
  assert.equal(rows.length, 1)
  await view.selectRows({ label: 'Tasks' }, rows)
  assertClean(view)
  assert.equal(options(view).length, LIMITS.cells)
  assert.ok(view.find({ label: 'Alternatives' }))
})

const cellOf = (tier: string, domain: string, route: string, effort: string | null = 'high') => ({
  ...data.cells[0],
  tier,
  domain,
  primary: { ...data.cells[0].primary!, route, effort, model: route }
})

/** Each domain says in its warning which cell the details show. */
const cells = [
  ['standard', '*', 'bistro/petit'],
  ['standard', 'coding', 'bistro/petit'],
  ['standard', 'review', 'cafe/grand'],
  ['standard', 'writing', 'bistro/petit'],
  ['frontier', 'coding', 'bistro/petit'],
  ['standard', 'korean', 'grocer/basil-2-free']
].map(([tier, domain, route]) => ({
  ...cellOf(tier, domain, route),
  warnings: [`Note for ${tier}/${domain}.`]
}))
const many = (changed = cells): State => ({ ...good, data: { ...data, cells: changed } })

const table = (view: TestPanel) => JSON.stringify(view.find({ label: 'Tasks' }))
const domains = (view: TestPanel) => view.find({ label: 'Domain' })
function options(view: TestPanel): { value: string; label: string }[] {
  return (domains(view)?.props.options ?? []) as { value: string; label: string }[]
}

const petit = rowKey('standard', 'bistro/petit', 'high')
const grand = rowKey('standard', 'cafe/grand', 'high')

test('puts the cells of one tier, route and effort into one row', async () => {
  const view = await open({ 'status.get': many() })
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), [
    petit,
    grand,
    rowKey('frontier', 'bistro/petit', 'high'),
    rowKey('standard', 'grocer/basil-2-free', 'high')
  ])
  assert.match(table(view), /coding \+2"/)
  assert.match(table(view), /free · basil-2"/)
  assertClean(view)
})

test('makes different rows for a different effort, and one row per tier without a route', async () => {
  const none = (tier: string, domain: string) => ({
    ...cellOf(tier, domain, 'bistro/petit'),
    primary: null
  })
  const mixed = [
    cellOf('fast', 'coding', 'bistro/petit'),
    cellOf('fast', 'review', 'bistro/petit', null),
    none('fast', '*'),
    none('standard', 'coding'),
    none('fast', 'writing')
  ]
  const view = await open({ 'status.get': many(mixed) })
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), [
    rowKey('fast', 'bistro/petit', 'high'),
    rowKey('fast', 'bistro/petit', null),
    rowKey('fast'),
    rowKey('standard')
  ])
  assert.match(table(view), /"writing, other"/)
  assertClean(view)
})

test('selects the first domain of a row, and then the domain that the user selects', async () => {
  const view = await open({ 'status.get': many() })
  await view.selectRows({ label: 'Tasks' }, [petit])
  assert.deepEqual(
    options(view).map((option) => option.label),
    ['coding', 'writing', 'other']
  )
  assert.equal(domains(view)?.props.value, 'standard/coding')
  assert.match(text(view), /Note for standard\/coding\./)

  await view.select({ label: 'Domain' }, 'standard/*')
  assert.equal(domains(view)?.props.value, 'standard/*')
  assert.match(text(view), /Note for standard\/\*\./)

  await view.selectRows({ label: 'Tasks' }, [grand])
  assert.equal(domains(view), null)
  assert.match(text(view), /Note for standard\/review\./)
  assertClean(view)
})

test('keeps the selected domain when a new read changes the rows', async () => {
  let state = many()
  const view = await open({ 'status.get': () => state })
  await view.selectRows({ label: 'Tasks' }, [petit])
  await view.select({ label: 'Domain' }, 'standard/writing')

  // Only the quota changes, so the row keeps its key.
  state = many(cells.map((cell) => ({ ...cell, primary: { ...cell.primary, grade: 'AMBER' } })))
  await view.post('status.changed', {})
  assert.deepEqual(view.find({ label: 'Tasks' })?.props.selected, [petit])
  assert.equal(domains(view)?.props.value, 'standard/writing')

  // The cell moves to the row of a different route.
  const moved = cellOf('standard', 'writing', 'cafe/grand').primary
  state = many(
    cells.map((cell) => (cell.domain === 'writing' ? { ...cell, primary: moved } : cell))
  )
  await view.post('status.changed', {})
  assert.deepEqual(view.find({ label: 'Tasks' })?.props.selected, [grand])
  assert.equal(domains(view)?.props.value, 'standard/writing')

  // The cell is gone.
  state = many(cells.filter((cell) => cell.domain !== 'writing'))
  await view.post('status.changed', {})
  assert.deepEqual(view.find({ label: 'Tasks' })?.props.selected, [])
  assert.match(text(view), /Select a task/)
  assertClean(view)
})

test('says that a pool is expiring, and writes usage problems in plain English', async () => {
  const shown = {
    ...data,
    pools: [{ ...data.pools[0], expiring: true }],
    problems: [
      { name: 'bistro', reason: 'too_old' },
      { name: 'cellar', reason: 'new_code' }
    ]
  }
  const view = await open({ 'status.get': { ...good, data: shown } })
  assert.match(text(view), /GREEN expiring/)
  assert.match(text(view), /The quota reading is too old\./)
  assert.match(text(view), /new_code/)
  assert.ok(!text(view).includes('too_old'))
  assertClean(view)
})
