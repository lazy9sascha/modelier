import { assert, test } from 'orca/testing'
import { choicesOutput, leaderOutput, output } from './fixture.ts'
import {
  LIMITS,
  parseChoiceResult,
  parseChoices,
  parseLeaders,
  parsePriorityResult,
  parseStatus,
  TooMuch,
  UnknownSchema
} from './status.ts'

type Loose = any

/** The example object with one change. */
function changed(change: (value: Loose) => void): string {
  const value: Loose = structuredClone(output)
  change(value)
  return JSON.stringify(value)
}

const pool = (v: Loose) => v.pools[0]
const window = (v: Loose) => v.pools[0].windows[0]
const primary = (v: Loose) => v.cells[0].primary

test('refuses a wrong type and an unknown grade', () => {
  const changes: Record<string, (v: Loose) => void> = {
    'time is a number': (v) => (v.time = 123),
    'pool grade is unknown': (v) => (pool(v).grade = 'BLUE'),
    'pool source is a number': (v) => (pool(v).source = 1),
    'route grade is unknown': (v) => (primary(v).grade = 'BLUE'),
    'expiring is a text': (v) => (pool(v).expiring = 'no'),
    'unmetered is a text': (v) => (pool(v).unmetered = 'true'),
    'plan is a number': (v) => (pool(v).plan = 1),
    'pace is a number': (v) => (pool(v).pace = 1),
    'pool reason is null': (v) => (pool(v).reason = null),
    'used_pct is a text': (v) => (window(v).used_pct = '99'),
    'used_pct is missing': (v) => delete window(v).used_pct,
    'resets_at is a number': (v) => (window(v).resets_at = 42),
    'resets_at is not a time': (v) => (window(v).resets_at = 'soon'),
    'effort is an object': (v) => (primary(v).effort = {}),
    'effort is missing': (v) => delete primary(v).effort,
    'score is a text': (v) => (primary(v).score = '15'),
    'blind is null': (v) => (primary(v).blind = null),
    'model is a number': (v) => (primary(v).model = 99),
    'primary is missing': (v) => delete v.cells[0].primary,
    'a warning is a number': (v) => (v.cells[0].warnings = [1]),
    'rules is null': (v) => (v.rules = null),
    'rules amber is text': (v) => (v.rules.amber = '60'),
    'rules red is null': (v) => (v.rules.red = null),
    'rules daily_pct is text': (v) => (v.rules.daily_pct = '14'),
    'rules expiring_hours is boolean': (v) => (v.rules.expiring_hours = false),
    'rules expiring_max_pct is null': (v) => (v.rules.expiring_max_pct = null),
    'rules quiet_hours has one item': (v) => (v.rules.quiet_hours = [0]),
    'rules quiet_hours has three items': (v) => (v.rules.quiet_hours = [0, 8, 9]),
    'rules quiet_hours has text': (v) => (v.rules.quiet_hours = ['0', '8']),
    'rules timezone is null': (v) => (v.rules.timezone = null),
    'rules mode is unknown': (v) => (v.rules.mode = 'strict')
  }
  const taken = Object.entries(changes).filter(([, change]) => {
    try {
      parseStatus(changed(change))
      return true
    } catch {
      return false
    }
  })
  assert.deepEqual(
    taken.map(([name]) => name),
    []
  )
})

test('takes each grade, and null where the contract permits it', () => {
  for (const grade of ['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN']) {
    assert.equal(parseStatus(changed((v) => (pool(v).grade = grade))).pools[0].grade, grade)
  }
  const data = parseStatus(
    changed((v) => {
      pool(v).pace = null
      pool(v).source = null
      window(v).used_pct = null
      window(v).resets_at = null
      primary(v).effort = null
      v.rules.quiet_hours = null
      v.rules.mode = null
    })
  )
  assert.equal(data.cells[0].primary?.effort, null)
  assert.equal(data.pools[0].windows[0].usedPct, null)
  assert.equal(data.pools[0].source, null)
  assert.equal(data.rules?.quietHours, null)
  assert.equal(data.rules?.mode, null)
})

test('accepts older status without source or rules, and partial rules', () => {
  const older = parseStatus(
    changed((v) => {
      delete pool(v).source
      delete v.rules
    })
  )
  assert.equal(older.pools[0].source, undefined)
  assert.equal(older.rules, undefined)

  const partial = parseStatus(
    changed((v) => {
      v.rules = { amber: 60, mode: 'block' }
    })
  )
  assert.deepEqual(partial.rules, { amber: 60, mode: 'block' })
})

test('parses the real modelier status --json output shape from show-plan', () => {
  const realShape = {
    schema: 1,
    time: '2030-01-01T00:00:00Z',
    rules: {
      amber: 60,
      red: 85,
      daily_pct: 14.3,
      expiring_hours: 16,
      expiring_max_pct: 98,
      quiet_hours: null,
      timezone: 'UTC',
      mode: null
    },
    pools: [
      {
        pool: 'grove',
        plan: null,
        source: null,
        grade: 'GREEN',
        expiring: false,
        pace: null,
        unmetered: true,
        reason: 'unmetered',
        windows: []
      },
      {
        pool: 'vine',
        plan: 'club',
        source: 'orca',
        grade: 'GREEN',
        expiring: true,
        pace: 'UNDER',
        unmetered: false,
        reason: 'weekly 92% expiring',
        windows: [{ window: 'weekly', used_pct: 92, resets_at: '2030-01-01T01:00:00Z' }]
      },
      {
        pool: 'wallet',
        plan: null,
        source: 'openrouter',
        grade: 'AMBER',
        expiring: false,
        pace: null,
        unmetered: false,
        reason: 'balance 4.50',
        windows: [{ window: 'balance', used_pct: null, resets_at: null }]
      }
    ],
    cells: [
      {
        tier: 'standard',
        domain: '*',
        primary: {
          route: 'vine/large',
          agent: 'vine-cli',
          model: 'vine-large',
          effort: 'high',
          vendor: 'vine',
          pool: 'vine',
          grade: 'GREEN',
          score: 10,
          overflow: false,
          blind: false,
          reason: 'weekly 92% expiring'
        },
        alternatives: [],
        rejected: [],
        warnings: []
      }
    ],
    usage_problems: [],
    choices: {
      applied: ['p1'],
      unused: [],
      notes: [{ id: 'n1', text: 'Ask first' }]
    }
  }
  const parsed = parseStatus(JSON.stringify(realShape))
  assert.deepEqual(parsed.rules, {
    amber: 60,
    red: 85,
    dailyPct: 14.3,
    expiringHours: 16,
    expiringMaxPct: 98,
    quietHours: null,
    timezone: 'UTC',
    mode: null
  })
  assert.deepEqual(
    parsed.pools.map((p) => [p.pool, p.plan, p.source]),
    [
      ['grove', null, null],
      ['vine', 'club', 'orca'],
      ['wallet', null, 'openrouter']
    ]
  )
  assert.equal(parsed.cells[0].primary?.model, 'vine-large')
})

test('refuses a date that does not exist', () => {
  const dates = ['2030-02-31', '2030-02-29', '2030-04-31', '2030-13-01', '2030-00-10']
  for (const date of dates) {
    const at = `${date}T00:00:00Z`
    assert.throws(() => parseStatus(changed((v) => (window(v).resets_at = at))))
    assert.throws(() => parseStatus(changed((v) => (v.time = at))))
  }
  assert.throws(() => parseStatus(changed((v) => (v.time = '2030-01-01T24:00:00Z'))))
  const leap = parseStatus(changed((v) => (window(v).resets_at = '2028-02-29T23:59:59+09:00')))
  assert.equal(leap.pools[0].windows[0].resetsAt, Date.parse('2028-02-29T14:59:59Z'))
})

const times = (count: number, value: Loose): Loose[] => Array(count).fill(value)

function isTooMuch(output: string): boolean {
  try {
    parseStatus(output)
    return false
  } catch (error) {
    return error instanceof TooMuch
  }
}

test('takes data at each limit and refuses one more', () => {
  const rejectedRoute = output.cells[0].rejected[0]
  const lists: Record<string, [number, (v: Loose, count: number) => void]> = {
    pools: [LIMITS.pools, (v, n) => (v.pools = times(n, { ...pool(v), windows: [] }))],
    'windows in total': [
      LIMITS.windows,
      (v, n) => {
        const half = Math.floor(n / 2)
        const part = (count: number) => ({ ...pool(v), windows: times(count, window(v)) })
        v.pools = [part(half), part(n - half)]
      }
    ],
    cells: [LIMITS.cells, (v, n) => (v.cells = times(n, v.cells[0]))],
    alternatives: [LIMITS.routes, (v, n) => (v.cells[0].alternatives = times(n, primary(v)))],
    rejected: [LIMITS.routes, (v, n) => (v.cells[0].rejected = times(n, rejectedRoute))],
    warnings: [LIMITS.warnings, (v, n) => (v.cells[0].warnings = times(n, 'w'))],
    problems: [
      LIMITS.problems,
      (v, n) => (v.usage_problems = times(n, { pool: 'bistro', reason: 'too_old' }))
    ],
    text: [LIMITS.text, (v, n) => (primary(v).model = 'm'.repeat(n))],
    'text that no one shows': [LIMITS.text, (v, n) => (primary(v).vendor = 'v'.repeat(n))]
  }
  for (const [name, [limit, change]] of Object.entries(lists)) {
    parseStatus(changed((v) => change(v, limit)))
    assert.ok(isTooMuch(changed((v) => change(v, limit + 1))), name)
  }
  // A quote is two characters in what Orca draws.
  assert.ok(isTooMuch(changed((v) => (primary(v).model = '"'.repeat(129)))))
})

function changedLeaders(change: (value: Loose) => void): string {
  const value: Loose = structuredClone(leaderOutput)
  change(value)
  return JSON.stringify(value)
}

test('gives the next leader and then the alternatives, with the fields that show', () => {
  assert.deepEqual(parseLeaders(JSON.stringify(leaderOutput)), [
    {
      route: 'bistro/chef',
      agent: 'bistro-cli',
      pool: 'bistro',
      model: 'bistro-grand',
      effort: 'high',
      grade: 'GREEN'
    },
    {
      route: 'cellar/sommelier',
      agent: 'bistro-cli',
      pool: 'bistro',
      model: 'cellar-reserve',
      effort: 'high',
      grade: 'AMBER'
    }
  ])
  const none = changedLeaders((v) => {
    v.next = null
    v.alternatives = []
  })
  assert.deepEqual(parseLeaders(none), [])
})

test('refuses a leader object with a wrong type, an unknown grade or an unknown schema', () => {
  const changes: Record<string, (v: Loose) => void> = {
    'current is missing': (v) => delete v.current,
    'current route is a number': (v) => (v.current.route = 1),
    'current grade is unknown': (v) => (v.current.grade = 'BLUE'),
    'current action is missing': (v) => delete v.current.action,
    'current reason is a number': (v) => (v.current.reason = 1),
    'next is missing': (v) => delete v.next,
    'alternatives is null': (v) => (v.alternatives = null),
    'rejected is missing': (v) => delete v.rejected,
    'usage_problems is missing': (v) => delete v.usage_problems,
    'model is a number': (v) => (v.next.model = 1),
    'agent is missing': (v) => delete v.next.agent,
    'effort is missing': (v) => delete v.next.effort,
    'emergency is a text': (v) => (v.next.emergency = 'no'),
    'grade is unknown': (v) => (v.alternatives[0].grade = 'BLUE')
  }
  const taken = Object.entries(changes).filter(([, change]) => {
    try {
      parseLeaders(changedLeaders(change))
      return true
    } catch {
      return false
    }
  })
  assert.deepEqual(
    taken.map(([name]) => name),
    []
  )
  assert.throws(
    () => parseLeaders(changedLeaders((v) => (v.schema = 2))),
    (error) => error instanceof UnknownSchema
  )
})

test('takes a leader object at each limit and refuses one more', () => {
  const turned = { route: 'cafe/grand', agent: 'cafe-cli', model: 'cafe-grand', reason: 'pool_RED' }
  const lists: Record<string, [number, (v: Loose, count: number) => void]> = {
    alternatives: [LIMITS.routes, (v, n) => (v.alternatives = times(n, v.next))],
    rejected: [LIMITS.routes, (v, n) => (v.rejected = times(n, turned))],
    problems: [
      LIMITS.problems,
      (v, n) => (v.usage_problems = times(n, { pool: 'bistro', reason: 'too_old' }))
    ],
    text: [LIMITS.text, (v, n) => (v.next.model = 'm'.repeat(n))]
  }
  for (const [limit, change] of Object.values(lists)) {
    parseLeaders(changedLeaders((v) => change(v, limit)))
    assert.throws(
      () => parseLeaders(changedLeaders((v) => change(v, limit + 1))),
      (error) => error instanceof TooMuch
    )
  }
})

test('parses priority and all choice lists from choices, counting value characters not escapes', () => {
  const without: Loose = structuredClone(choicesOutput)
  delete without.priority
  delete without.pins
  delete without.avoid
  delete without.limits
  delete without.notes
  assert.deepEqual(parseChoices(JSON.stringify(without)), {
    priority: 'balance',
    pins: [],
    avoid: [],
    limits: [],
    notes: []
  })

  // 499 letters + 1 double quote = 500 characters; 499 letters + 1 astral emoji = 500 code points.
  const quotedNote = `${'a'.repeat(499)}"`
  const emojiNote = `${'a'.repeat(499)}🌱`
  const full = {
    ...choicesOutput,
    pins: [{ id: 'p1', route: 'bistro/petit', tiers: ['standard'], effort: 'high', note: quotedNote }],
    avoid: [
      { id: 'a1', route: 'cafe/grand', tiers: ['frontier'] },
      { id: 'a2', vendor: 'cafe' },
      { id: 'a3', pool: 'cafe' }
    ],
    limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stop_at: 80 }],
    notes: [{ id: 'n1', text: emojiNote }]
  }
  const parsed = parseChoices(JSON.stringify(full))
  assert.equal(parsed.pins[0].effort, 'high')
  assert.equal(parsed.pins[0].note?.length, 500)
  assert.deepEqual(
    parsed.avoid.map((a) => [a.target, a.name]),
    [
      ['route', 'cafe/grand'],
      ['vendor', 'cafe'],
      ['pool', 'cafe']
    ]
  )
  assert.equal(parsed.limits[0].stopAt, 80)
  assert.equal([...parsed.notes[0].text].length, 500)
  assert.throws(
    () =>
      parseChoices(
        JSON.stringify({ ...choicesOutput, notes: [{ id: 'n1', text: `${'a'.repeat(500)}🌱` }] })
      ),
    (error) => error instanceof TooMuch
  )
})

test('refuses wrong schema, wrong action/priority/list or invalid fields in choices and actions', () => {
  assert.throws(
    () => parseChoices(JSON.stringify({ ...choicesOutput, schema: 2 })),
    (error) => error instanceof UnknownSchema
  )
  assert.throws(() => parseChoices(JSON.stringify({ ...choicesOutput, action: 'priority' })))
  for (const bad of ['fast', null, 1, {}]) {
    assert.throws(() => parseChoices(JSON.stringify({ ...choicesOutput, priority: bad })))
  }
  const badChoices: Loose[] = [
    { ...choicesOutput, pins: [{ id: 'p1' }] },
    { ...choicesOutput, avoid: [{ id: 'a1' }] },
    { ...choicesOutput, avoid: [{ id: 'a1', route: 'a', vendor: 'b' }] },
    { ...choicesOutput, limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stop_at: 101 }] },
    { ...choicesOutput, limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stop_at: -1 }] },
    { ...choicesOutput, notes: [{ id: 'n1', text: 1 }] },
    { ...choicesOutput, notes: [{ id: 'n1', text: 'x'.repeat(501) }] }
  ]
  for (const bad of badChoices) {
    assert.throws(() => parseChoices(JSON.stringify(bad)))
  }

  // Priority result must have action: "priority" and matching requested priority.
  assert.equal(
    parsePriorityResult(JSON.stringify({ schema: 1, action: 'priority', priority: 'saving' }), 'saving'),
    'saving'
  )
  assert.throws(() =>
    parsePriorityResult(JSON.stringify({ schema: 1, action: 'priority' }), 'balance')
  )
  assert.throws(() =>
    parsePriorityResult(JSON.stringify({ schema: 1, action: 'priority', priority: 'balance' }), 'saving')
  )
  assert.throws(() =>
    parsePriorityResult(JSON.stringify({ schema: 1, action: 'show', priority: 'saving' }), 'saving')
  )

  // Choice action result must match the command's valid action and list, and keeps warnings.
  assert.deepEqual(
    parseChoiceResult(
      JSON.stringify({ schema: 1, action: 'added', list: 'avoid', warnings: ['no leader is left'] }),
      'avoid'
    ),
    { action: 'added', warnings: ['no leader is left'] }
  )
  assert.deepEqual(
    parseChoiceResult(JSON.stringify({ schema: 1, action: 'removed', list: 'notes' }), 'remove'),
    { action: 'removed', warnings: [] }
  )
  assert.throws(() =>
    parseChoiceResult(JSON.stringify({ schema: 1, action: 'show', list: 'avoid' }), 'avoid')
  )
  assert.throws(() =>
    parseChoiceResult(JSON.stringify({ schema: 1, action: 'added', list: 'pins' }), 'avoid')
  )
  assert.throws(() =>
    parseChoiceResult(JSON.stringify({ schema: 1, action: 'added', list: 'pins' }), 'remove')
  )
  assert.throws(() =>
    parseChoiceResult(JSON.stringify({ schema: 1, action: 'replaced', list: 'avoid' }), 'avoid')
  )
})
