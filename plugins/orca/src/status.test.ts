import { assert, test } from 'orca/testing'
import { choicesOutput, leaderOutput, output } from './fixture.ts'
import { LIMITS, parseLeaders, parsePriority, parseStatus, TooMuch, UnknownSchema } from './status.ts'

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
    'a warning is a number': (v) => (v.cells[0].warnings = [1])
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
      window(v).used_pct = null
      window(v).resets_at = null
      primary(v).effort = null
    })
  )
  assert.equal(data.cells[0].primary?.effort, null)
  assert.equal(data.pools[0].windows[0].usedPct, null)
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

test('parses priority from choices, defaulting to balance when absent', () => {
  for (const priority of ['performance', 'balance', 'saving']) {
    assert.equal(parsePriority(JSON.stringify({ ...choicesOutput, priority })), priority)
  }
  const without: Loose = structuredClone(choicesOutput)
  delete without.priority
  assert.equal(parsePriority(JSON.stringify(without)), 'balance')
})

test('refuses an unknown schema or invalid priority in choices', () => {
  assert.throws(
    () => parsePriority(JSON.stringify({ ...choicesOutput, schema: 2 })),
    (error) => error instanceof UnknownSchema
  )
  for (const bad of ['fast', null, 1, {}]) {
    assert.throws(() => parsePriority(JSON.stringify({ ...choicesOutput, priority: bad })))
  }
})
