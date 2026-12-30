import { afterEach, assert, hostError, mockHost, mount, test, type TestPanel } from 'orca/testing'
import { output } from './fixture.ts'
import * as module from './panel.tsx'
import type { State } from './protocol.ts'
import { parseStatus } from './status.ts'

const data = parseStatus(JSON.stringify(output))
const good: State = { data, readAt: Date.now(), error: null, loading: false }

let panel: TestPanel | undefined
afterEach(() => panel?.unmount())

async function open(requests: Record<string, unknown>): Promise<TestPanel> {
  panel = await mount(module, { host: mockHost({ requests }) })
  return panel
}

const text = (view: TestPanel): string => JSON.stringify(view.tree())

function assertClean(view: TestPanel): void {
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.warnings, [])
  assert.deepEqual(view.refusals, [])
}

test('shows the pools and the cells, and the other routes of a selected cell', async () => {
  const view = await open({ 'status.get': good })
  assert.deepEqual(view.rowsOf({ label: 'Pools' }), ['bistro/weekly'])
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), ['standard/coding'])
  assert.match(text(view), /17% weekly/)
  assert.ok(!text(view).includes('cafe/grand'))

  await view.selectRows({ label: 'Tasks' }, ['standard/coding'])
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
  await view.selectRows({ label: 'Tasks' }, ['standard/coding'])
  assert.match(text(view), /No route is available\./)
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
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), ['standard/coding'])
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
  assert.deepEqual(view.rowsOf({ label: 'Tasks' }), ['standard/coding'])

  await view.press({ text: 'Read again' })
  assert.equal(reads, 2)
  assert.deepEqual(view.errors, [])
})

const numbered = <T,>(count: number, make: (name: string) => T): T[] =>
  Array.from({ length: count }, (_, index) => make(`n${index + 1}`))

test('shows 50 rows of each table and 50 more on request', async () => {
  const many = {
    ...data,
    pools: numbered(120, (name) => ({ ...data.pools[0], pool: name })),
    cells: numbered(120, (name) => ({ ...data.cells[0], domain: name }))
  }
  const view = await open({ 'status.get': { ...good, data: many } })
  assert.equal(view.rowsOf({ label: 'Pools' }).length, 50)
  assert.equal(view.rowsOf({ label: 'Tasks' }).length, 50)

  await view.press({ text: /Show 50 more\W+pool rows/ })
  assert.equal(view.rowsOf({ label: 'Pools' }).length, 100)
  assert.equal(view.rowsOf({ label: 'Tasks' }).length, 50)

  await view.press({ text: /Show 50 more\W+tasks/ })
  await view.press({ text: /Show 50 more\W+tasks/ })
  assert.equal(view.rowsOf({ label: 'Tasks' }).length, 120)
  assert.equal(view.find({ text: /Show 50 more\W+tasks/ }), null)
  assertClean(view)
})

test('reaches each of 5000 rejected routes without a drawing that Orca refuses', async () => {
  const rejected = numbered(5000, (name) => ({
    route: `cafe/${name}`,
    agent: 'cafe-cli',
    model: name,
    reason: 'pool_RED'
  }))
  const cells = [{ ...data.cells[0], rejected }]
  const view = await open({ 'status.get': { ...good, data: { ...data, cells } } })
  await view.selectRows({ label: 'Tasks' }, ['standard/coding'])
  assert.match(text(view), /cafe\/n50 /)
  assert.ok(!text(view).includes('cafe/n51 '))
  assertClean(view)

  for (let page = 1; page < 100; page += 1) {
    await view.press({ text: /Show 50 more\W+rejected routes/ })
  }
  assert.match(text(view), /cafe\/n5000 /)
  assert.equal(view.find({ text: /Show 50 more\W+rejected routes/ }), null)

  await view.press({ text: /Show earlier\W+rejected routes/ })
  assert.match(text(view), /cafe\/n4451 /)
  assertClean(view)
})

test('shows the last rows when a list becomes shorter than the page', async () => {
  const pools = (count: number) =>
    numbered(count, (name) => ({ ...data.pools[0], pool: name }))
  let state: State = { ...good, data: { ...data, pools: pools(600) } }
  const view = await open({ 'status.get': () => state })
  for (let page = 1; page < 12; page += 1) {
    await view.press({ text: /Show 50 more\W+pool rows/ })
  }
  assert.equal(view.rowsOf({ label: 'Pools' }).length, 500)

  state = { ...good, data: { ...data, pools: pools(60) } }
  await view.post('status.changed', {})
  assert.equal(view.rowsOf({ label: 'Pools' }).length, 60)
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
