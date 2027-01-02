// `orca plugin check` renders the panel once per scenario. Each one answers `status.get` itself.
// The command does not exist, so the worker that check mounts never runs a real modelier.
// A scenario cannot set the language of Orca, so check draws only English. `panel.test.tsx` draws
// the Korean panel.
import { defineCheck } from 'orca/testing'
import { leaderOutput, output } from './fixture.ts'
import type { Cell, Route, State, Status } from './protocol.ts'
import { parseLeaders, parseStatus } from './status.ts'

const example = parseStatus(JSON.stringify(output))
const leaders = parseLeaders(JSON.stringify(leaderOutput))
const READ_AT = Date.now()
const inHours = (hours: number) => READ_AT + hours * 3_600_000

function cell(tier: string, domain: string, route: Partial<Route>): Cell {
  const [first] = example.cells
  return { ...first, tier, domain, primary: { ...first.primary!, ...route } }
}

// Long names and each form of a card, to see them in a narrow side bar.
const data: Status = {
  ...example,
  pools: [
    {
      pool: 'antigravity_3p',
      grade: 'RED',
      expiring: false,
      unmetered: false,
      windows: [{ window: 'weekly', usedPct: 91, resetsAt: inHours(40) }]
    },
    {
      pool: 'bistro',
      plan: 'club',
      grade: 'GREEN',
      expiring: true,
      unmetered: false,
      windows: [
        { window: '5h', usedPct: 8, resetsAt: inHours(3) },
        { window: 'weekly', usedPct: 17, resetsAt: inHours(12) },
        { window: 'monthly', usedPct: null, resetsAt: null }
      ]
    },
    { pool: 'grocer', grade: 'GREEN', expiring: false, unmetered: true, windows: [] }
  ],
  cells: [
    {
      ...cell('frontier', 'coding', { model: 'claude-opus-9-1' }),
      alternatives: [{ ...example.cells[0].primary!, model: 'auto', agent: 'bistro-cli' }]
    },
    // One group for these domains.
    ...['*', 'coding', 'reasoning', 'planning', 'writing'].map((domain) =>
      cell('standard', domain, {})
    ),
    // A free model and a paid model with the same long name.
    cell('fast', 'coding', {
      route: 'grocer/free',
      pool: 'grocer',
      model: 'grocer/greengrocer-v4.1-flash-free',
      grade: 'AMBER'
    }),
    cell('fast', 'visual', { route: 'grocer/paid', model: 'grocer-go/greengrocer-v4.1-flash' }),
    { ...example.cells[0], tier: 'trivial', domain: '*', primary: null }
  ]
}

function scenario(state: Partial<State>) {
  return {
    settings: { command: 'modelier-absent-in-check' },
    requests: {
      'status.get': {
        data: null,
        leaders: null,
        priority: null,
        readAt: null,
        error: null,
        loading: false,
        ...state
      }
    }
  }
}

export default defineCheck({
  reading: scenario({ loading: true }),
  read: scenario({ data, leaders, priority: 'balance', readAt: READ_AT }),
  withoutLeaders: scenario({ data, readAt: READ_AT }),
  missing: scenario({
    error: { kind: 'not_found', message: 'The modelier command was not found.' }
  }),
  stale: scenario({
    data: { ...data, problems: [{ name: 'bistro', reason: 'too_old' }] },
    leaders,
    readAt: READ_AT,
    error: { kind: 'failed', message: 'modelier stopped with exit code 2.', value: 2 }
  })
})
