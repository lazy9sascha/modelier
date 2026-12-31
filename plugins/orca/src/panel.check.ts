// `orca plugin check` renders the panel once per scenario. Each one answers `status.get` itself.
// The command does not exist, so the worker that check mounts never runs a real modelier.
import { defineCheck } from 'orca/testing'
import { output } from './fixture.ts'
import type { Cell, Route, State, Status } from './protocol.ts'
import { parseStatus } from './status.ts'

const example = parseStatus(JSON.stringify(output))
const READ_AT = Date.now()
const inHours = (hours: number) => READ_AT + hours * 3_600_000

function cell(domain: string, route: Partial<Route>): Cell {
  const [first] = example.cells
  return { ...first, domain, primary: { ...first.primary!, ...route } }
}

// More rows than the contract example, to see the tables in a narrow side bar.
const data: Status = {
  ...example,
  pools: [
    {
      pool: 'bistro',
      grade: 'GREEN',
      expiring: false,
      unmetered: false,
      windows: [
        { window: '5h', usedPct: 8, resetsAt: inHours(3) },
        { window: 'weekly', usedPct: 17, resetsAt: inHours(120) }
      ]
    },
    {
      pool: 'cafe',
      grade: 'RED',
      expiring: true,
      unmetered: false,
      windows: [{ window: 'weekly', usedPct: 91, resetsAt: inHours(40) }]
    },
    { pool: 'grocer', grade: 'GREEN', expiring: false, unmetered: true, windows: [] }
  ],
  cells: [
    // One row for these five domains.
    ...['*', 'coding', 'reasoning', 'planning', 'writing'].map((domain) => cell(domain, {})),
    // A free model and a paid model with the same long name.
    cell('korean', { route: 'grocer/free', model: 'grocer/greengrocer-v4.1-flash-free' }),
    cell('visual', { route: 'grocer/paid', model: 'grocer-go/greengrocer-v4.1-flash' }),
    { ...example.cells[0], domain: 'review', primary: null }
  ]
}

function scenario(state: Partial<State>) {
  return {
    settings: { command: 'modelier-absent-in-check' },
    requests: {
      'status.get': { data: null, readAt: null, error: null, loading: false, ...state }
    }
  }
}

export default defineCheck({
  reading: scenario({ loading: true }),
  read: scenario({ data, readAt: READ_AT }),
  missing: scenario({
    error: { kind: 'not_found', message: 'The modelier command was not found.' }
  }),
  stale: scenario({
    data: { ...data, problems: [{ name: 'bistro', reason: 'too_old' }] },
    readAt: READ_AT,
    error: { kind: 'failed', message: 'modelier stopped with exit code 2.' }
  })
})
