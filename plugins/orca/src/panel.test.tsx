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
