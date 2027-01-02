import {
  afterEach,
  assert,
  hostError,
  mockHost,
  mount,
  test,
  type TestElement,
  type TestPanel
} from 'orca/testing'
import { leaderOutput, output } from './fixture.ts'
import * as module from './panel.tsx'
import type { Cell, Pool, ReadError, Route, State } from './protocol.ts'
import { LIMITS, parseLeaders, parseStatus } from './status.ts'

const data = parseStatus(JSON.stringify(output))
const leaders = parseLeaders(JSON.stringify(leaderOutput))
const good: State = {
  data,
  leaders,
  priority: 'balance',
  readAt: Date.now(),
  error: null,
  loading: false
}

let panel: TestPanel | undefined
afterEach(() => panel?.unmount())

async function open(requests: Record<string, unknown>, locale?: string): Promise<TestPanel> {
  panel = await mount(module, { host: mockHost({ requests }), locale })
  return panel
}
const show = (state: Partial<State> = {}, locale?: string): Promise<TestPanel> =>
  open({ 'status.get': { ...good, ...state } }, locale)

function assertClean(view: TestPanel): void {
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.warnings, [])
  assert.deepEqual(view.refusals, [])
}

/** The words of each card of the selected tab. */
const cards = (view: TestPanel): TestElement[] => view.findAll({ type: 'Card' })
const titles = (view: TestPanel) => cards(view).map((card) => card.label)
function card(view: TestPanel, title: string): TestElement {
  const found = view.find({ type: 'Card', label: title })
  assert.ok(found, `no card ${title}`)
  return found
}
/** All that a person reads in the panel. */
const all = (view: TestPanel): string => JSON.stringify(view.tree())

const usage = (view: TestPanel) => view.select({ type: 'Tabs' }, 'usage')

/** The Collapsible of the card at `index`. */
function details(view: TestPanel, index = 0): TestElement {
  return view.findAll({ type: 'Collapsible' })[index]
}
const items = (view: TestPanel) => view.findAll({ type: 'ListItem' })
const item = (view: TestPanel, label: string) => {
  const found = items(view).find((each) => each.label === label)
  assert.ok(found, `no item ${label}`)
  return found
}
const domains = (view: TestPanel) => view.find({ label: 'Domain' })
const options = (view: TestPanel) =>
  (domains(view)?.props.options ?? []) as { value: string; label: string }[]

const route = (model: string, change: Partial<Route> = {}): Route => ({
  ...data.cells[0].primary!,
  route: `route/${model}`,
  model,
  ...change
})
const cellOf = (tier: string, domain: string, model: string, change: Partial<Cell> = {}): Cell => ({
  ...data.cells[0],
  tier,
  domain,
  warnings: [`Note for ${tier}/${domain}.`],
  primary: route(model),
  rejected: [],
  ...change
})
const withCells = (cells: Cell[]): State => ({ ...good, data: { ...data, cells } })

test('shows the leader and one card for each tier with cells, in a fixed order', async () => {
  const cells = ['trivial', 'standard', 'frontier'].map((tier) => cellOf(tier, 'coding', 'basil'))
  const view = await show({ data: { ...data, cells } })
  assert.deepEqual(titles(view), ['Leader', 'Hard', 'Normal', 'Tiny'])
  const leader = card(view, 'Leader').text
  assert.match(leader, /bistro-grand/)
  assert.match(leader, /Plenty/)
  assert.match(leader, /Effort high/)
  assert.match(leader, /Next: cellar-reserve/)
  assert.ok(!all(view).includes('Active'))
  assertClean(view)
})

test('shows the model, the effort, the grade and the next route of a tier', async () => {
  const cells = [
    cellOf('standard', 'coding', 'claude-opus-9-1', {
      primary: route('claude-opus-9-1', { grade: 'AMBER', effort: 'medium' }),
      alternatives: [route('gpt-9.1-nova'), route('basil')],
      rejected: [
        { route: 'a', agent: 'a', model: 'thyme', reason: 'excluded_vendor' },
        { route: 'b', agent: 'b', model: 'cafe-grand', reason: 'vetoed_by_cafe' },
        { route: 'c', agent: 'c', model: 'sage', reason: 'pool_RED' }
      ]
    })
  ]
  const view = await show({ data: { ...data, cells } })
  const text = card(view, 'Normal').text
  assert.match(text, /Claude Opus 9\.1/)
  assert.match(text, /Effort medium/)
  assert.match(text, /Go easy/)
  assert.match(text, /If blocked: GPT-9\.1 Nova/)
  assert.ok(!text.includes('Not used'))
  assertClean(view)

  // Without a route, the card gives the first rejection that comes from the quota.
  view.unmount()
  const blocked = await show({ data: { ...data, cells: [{ ...cells[0], primary: null }] } })
  const reason = card(blocked, 'Normal').text
  assert.match(reason, /Not used: cafe-grand\. Pool cafe is RED and blocks it\./)
  assert.ok(!reason.includes('thyme'))
  assert.ok(!reason.includes('sage'))
  assertClean(blocked)
})

test('gives a rejection line only for the quota', async () => {
  const rejected = [{ route: 'a', agent: 'a', model: 'thyme', reason: 'excluded_vendor' }]
  const view = await show(withCells([cellOf('fast', 'coding', 'basil', { rejected })]))
  assert.ok(!all(view).includes('Not used'))
  assert.match(card(view, 'Quick').text, /If blocked: none/)
  assertClean(view)
})

test('uses the cell coding, or else the cell *', async () => {
  const view = await show(
    withCells([
      cellOf('frontier', '*', 'sage'),
      cellOf('frontier', 'coding', 'basil'),
      cellOf('standard', '*', 'thyme'),
      cellOf('standard', 'review', 'mint'),
      cellOf('fast', 'review', 'mint'),
      cellOf('trivial', 'coding', 'mint', { primary: null })
    ])
  )
  assert.match(card(view, 'Hard').text, /basil/)
  assert.ok(!card(view, 'Hard').text.includes('sage'))
  assert.match(card(view, 'Normal').text, /thyme/)
  assert.match(card(view, 'Quick').text, /no model for coding/)
  assert.ok(!card(view, 'Quick').text.includes('mint'))
  assert.match(card(view, 'Tiny').text, /No route is available\./)
  assertClean(view)
})

test('gives a tier that the plugin does not know its own card', async () => {
  const view = await show(withCells([cellOf('banquet', '*', 'basil')]))
  assert.deepEqual(titles(view), ['Leader', 'banquet'])
  assertClean(view)
})

const several = [
  cellOf('standard', '*', 'basil'),
  cellOf('standard', 'review', 'grocer/basil-2-free', {
    alternatives: [route('cellar-reserve', { reason: 'weekly 61%' })],
    rejected: [{ route: 'cafe/grand', agent: 'cafe', model: 'cafe-grand', reason: 'pool_RED' }]
  }),
  cellOf('standard', 'coding', 'basil'),
  cellOf('standard', 'writing', 'basil')
]

test('has all routes, rejections and warnings of each cell in the closed details', async () => {
  const view = await show(withCells(several))
  assert.equal(details(view).props.open, false)
  assert.ok(!all(view).includes('Note for'))
  assert.equal(items(view).length, 0)

  await view.toggle(details(view))
  // The group of the card goes first, and then the other groups of the tier.
  assert.deepEqual(
    items(view)
      .slice(0, 2)
      .map((each) => each.label),
    ['coding +2', 'review']
  )
  assert.match(item(view, 'review').text, /basil-2 \(free\) · Effort high/)
  assert.match(all(view), /Note for standard\/coding\./)
  assert.match(all(view), /route\/basil · Effort high · Plenty · 5h 8%, weekly 17%/)

  await view.press(item(view, 'review'))
  assert.match(all(view), /Note for standard\/review\./)
  // The details have the full ID.
  item(view, 'grocer/basil-2-free')
  assert.match(item(view, 'cellar-reserve').text, /weekly 61%/)
  assert.match(item(view, 'cafe-grand').text, /cafe\/grand · The pool is RED\./)
  assert.equal(domains(view), null)

  await view.toggle(details(view))
  assert.ok(!all(view).includes('Note for'))
  assertClean(view)
})

test('selects the cell of the card, and then the domain that the user selects', async () => {
  const view = await show(withCells(several))
  await view.toggle(details(view))
  assert.deepEqual(
    options(view).map((option) => option.label),
    ['coding', 'writing', 'other']
  )
  assert.equal(domains(view)?.props.value, 'standard/coding')
  await view.select({ label: 'Domain' }, 'standard/*')
  assert.match(all(view), /Note for standard\/\*\./)
  assertClean(view)
})

test('opens the details of one tier at a time', async () => {
  const view = await show(
    withCells([cellOf('frontier', 'coding', 'sage'), cellOf('standard', 'coding', 'basil')])
  )
  await view.toggle(details(view, 0))
  await view.toggle(details(view, 1))
  assert.deepEqual(
    [details(view, 0), details(view, 1)].map((each) => each.props.open),
    [false, true]
  )
  assert.match(all(view), /Note for standard\/coding\./)
  assert.ok(!all(view).includes('Note for frontier/coding.'))
  assertClean(view)
})

test('keeps the open details and the selected domain when a new read moves a cell', async () => {
  let state = withCells(several)
  const view = await open({ 'status.get': () => state })
  await view.toggle(details(view))
  await view.select({ label: 'Domain' }, 'standard/writing')

  state = withCells(
    several.map((cell) => (cell.domain === 'writing' ? { ...cell, primary: route('mint') } : cell))
  )
  await view.post('status.changed', {})
  assert.equal(details(view).props.open, true)
  assert.match(all(view), /Note for standard\/writing\./)
  assert.equal(item(view, 'writing').props.current, true)

  // The cell is gone.
  state = withCells(several.filter((cell) => cell.domain !== 'writing'))
  await view.post('status.changed', {})
  assert.match(all(view), /Note for standard\/coding\./)
  assertClean(view)
})

test('never shows the same name for two different models', async () => {
  const cells = [
    cellOf('standard', 'coding', 'grocer/basil', {
      alternatives: [route('market/basil', { route: 'market/basil' })]
    })
  ]
  const view = await show({ data: { ...data, cells } })
  const text = card(view, 'Normal').text
  assert.match(text, /grocer\/basil/)
  assert.match(text, /If blocked: market\/basil/)
  assertClean(view)
})

test('puts the word free in the name of a free model, without a badge', async () => {
  const cells = [
    cellOf('standard', 'coding', 'deepseek-v9.1-spark-free', {
      alternatives: [route('deepseek-v9.1-spark'), route('thyme:free')]
    })
  ]
  const free = [{ ...leaders[0], model: 'basil-free' }, { ...leaders[1], model: 'basil' }]
  const view = await show({ data: { ...data, cells }, leaders: free })
  const text = card(view, 'Normal').text
  assert.match(text, /DeepSeek V9\.1 Spark \(free\)/)
  assert.match(text, /If blocked: DeepSeek V9\.1 Spark$|If blocked: DeepSeek V9\.1 Spark Details/)
  assert.match(card(view, 'Leader').text, /basil \(free\).*Next: basil$/)
  assert.ok(!view.find({ type: 'Badge', text: /free/i }))
  assertClean(view)
})

test('shows the ID auto with its agent on the cards and in the details', async () => {
  const cells = [
    cellOf('standard', 'coding', 'auto', {
      primary: route('auto', { agent: 'bistro-cli' }),
      alternatives: [route('auto', { route: 'cafe/auto', agent: 'cafe-cli' })],
      rejected: [{ route: 'a', agent: 'grocer-cli', model: 'auto', reason: 'pool_RED' }]
    })
  ]
  const view = await show({
    data: { ...data, cells },
    leaders: [{ ...leaders[0], model: 'auto', agent: 'cellar-cli' }]
  })
  assert.match(card(view, 'Leader').text, /auto \(cellar-cli\)/)
  const text = card(view, 'Normal').text
  assert.match(text, /auto \(bistro-cli\)/)
  assert.match(text, /If blocked: auto \(cafe-cli\)/)
  await view.toggle(details(view))
  for (const agent of ['bistro-cli', 'cafe-cli', 'grocer-cli']) item(view, `auto (${agent})`)
  assertClean(view)
})

test('shows readable names of the services in all their places', async () => {
  const cells = [
    cellOf('standard', 'coding', 'basil', {
      primary: route('basil', { reason: 'weekly 3%; antigravity_3p: weekly 9%' }),
      rejected: [{ route: 'a', agent: 'a', model: 'sage', reason: 'vetoed_by_opencode_go' }]
    })
  ]
  const pools = [pool('antigravity_gemini', 'GREEN'), pool('cellar', 'GREEN')]
  const problems = [
    { name: 'minimax', reason: 'too_old' },
    { name: 'command 1', reason: 'command_failed' }
  ]
  const view = await show({ data: { pools, cells, problems } })
  assert.match(all(view), /MiniMax: The quota reading is too old\./)
  assert.match(all(view), /command 1: /)
  await view.toggle(details(view))
  assert.match(all(view), /weekly 3%; Antigravity · Claude\/GPT: weekly 9%/)
  assert.match(item(view, 'sage').text, /Pool OpenCode Go is RED and blocks it\./)
  await usage(view)
  assert.deepEqual(titles(view), ['Antigravity · Gemini', 'cellar'])
  assert.deepEqual(bars(view)[0], ['Antigravity · Gemini Weekly', 83])
  assertClean(view)
})

test('says in Korean that a RED pool stopped a route', async () => {
  const said: [string, RegExp][] = [
    ['pool_RED', /제외: sage\. 한도에 걸렸습니다\./],
    ['overflow_not_permitted', /한도에 걸렸고, 유료 추가 사용은 허용되지 않습니다\./],
    ['vetoed_by_claude', /Claude 한도에 걸려서 막혔습니다\./]
  ]
  for (const [reason, pattern] of said) {
    const rejected = [{ route: 'a', agent: 'a', model: 'sage', reason }]
    const view = await show(withCells([cellOf('fast', 'coding', 'basil', { primary: null, rejected })]), 'ko')
    assert.match(card(view, '빠른 일').text, pattern)
    assertClean(view)
    await view.unmount()
  }
})

test('hides the leader section without leaders, and says when none is available', async () => {
  const view = await show({ leaders: null })
  assert.deepEqual(titles(view), ['Normal'])
  assertClean(view)
  await view.unmount()

  const none = await show({ leaders: [] })
  assert.match(card(none, 'Leader').text, /No leader is available\./)
  assertClean(none)
})

const pool = (name: string, grade: string, change: Partial<Pool> = {}): Pool => ({
  pool: name,
  grade,
  expiring: false,
  unmetered: false,
  windows: [{ window: 'weekly', usedPct: 17, resetsAt: Date.now() + 3_600_000 }],
  ...change
})
const bars = (view: TestPanel) =>
  view.findAll({ type: 'Progress' }).map((bar) => [bar.label, bar.props.value])

test('uses the main pool and plan on model cards and usage titles', async () => {
  const raw = {
    ...output,
    pools: [
      { ...output.pools[0], plan: 'plus XL' },
      { ...output.pools[0], pool: 'market', plan: 'club' },
      { ...output.pools[0], pool: 'grocer Free', plan: 'free' }
    ]
  }
  const view = await show({
    data: parseStatus(JSON.stringify(raw)),
    leaders: [{ ...leaders[0], pool: 'market' }]
  })
  assert.match(cards(view)[0].text, /market · Club/)
  assert.match(cards(view)[1].text, /bistro · Plus XL/)
  await usage(view)
  assert.deepEqual(titles(view), ['bistro · Plus XL', 'market · Club', 'grocer Free'])
  assertClean(view)
})

test('shows pool names with an older status without plans', async () => {
  const view = await show()
  const labels = view.findAll({ type: 'Text' }).filter((text) => text.text === 'bistro')
  assert.equal(labels.length, 2)
  for (const label of labels) {
    assert.equal(label.props.muted, true)
    assert.equal(label.props.size, 'sm')
  }
  await usage(view)
  assert.deepEqual(titles(view), ['bistro'])
  assertClean(view)
})

test('shows a card for each pool with the percentage that is left, and RED pools last', async () => {
  const windows = [
    { window: '5h', usedPct: -5, resetsAt: null },
    { window: 'weekly', usedPct: 130, resetsAt: null },
    { window: 'monthly', usedPct: 16.6, resetsAt: Date.now() + 3_600_000 },
    { window: 'daily', usedPct: null, resetsAt: null }
  ]
  const pools = [
    pool('cafe', 'RED'),
    pool('bistro', 'GREEN', { windows }),
    pool('grocer', 'GREEN', { unmetered: true, windows: [] }),
    pool('cellar', 'UNKNOWN', { windows: [] })
  ]
  const view = await show({ data: { ...data, pools } })
  await usage(view)
  assert.deepEqual(titles(view), ['bistro', 'grocer', 'cellar', 'cafe'])
  assert.deepEqual(bars(view), [
    ['bistro 5-hour', 100],
    ['bistro Weekly', 0],
    ['bistro Monthly', 83],
    ['cafe Weekly', 83]
  ])
  const text = card(view, 'bistro').text
  assert.match(text, /5-hour: 100% left/)
  assert.match(text, /Weekly: 0% left/)
  assert.match(text, /Monthly: 83% left · resets/)
  assert.match(text, /daily: unknown/)
  assert.ok(card(view, 'bistro').text.includes('Plenty'))
  assert.match(card(view, 'grocer').text, /No limit/)
  assert.match(card(view, 'cellar').text, /Unknown.*unknown/)
  assert.match(card(view, 'cafe').text, /Stop/)
  assertClean(view)
})

test('shows each grade in words and with a tone, also for an expiring pool', async () => {
  const grades = ['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN']
  const pools = [
    ...grades.map((grade) => pool(grade.toLowerCase(), grade)),
    pool('soon', 'GREEN', { expiring: true }),
    pool('late', 'AMBER', { expiring: true })
  ]
  const view = await show({ data: { ...data, pools } })
  await usage(view)
  const badges = view
    .findAll({ type: 'Badge' })
    .map((badge) => [badge.text, badge.props.tone])
  assert.deepEqual(badges, [
    ['Plenty', 'success'],
    ['Go easy', 'warning'],
    ['Problem', 'warning'],
    ['Unknown', 'neutral'],
    ['Use soon', 'success'],
    ['Go easy', 'warning'],
    ['Stop', 'danger']
  ])
  assert.match(card(view, 'late').text, /Resets soon/)
  assertClean(view)
})

test('speaks Korean for ko and ko-*, and English for all other languages', async () => {
  for (const locale of ['ko', 'ko-KR']) {
    const cells = ['frontier', 'standard', 'fast', 'trivial'].map((tier) =>
      cellOf(tier, 'coding', 'basil', {
        alternatives: [route('thyme-free')],
        rejected: [{ route: 'a', agent: 'a', model: 'sage', reason: 'limited_by_cafe' }]
      })
    )
    const view = await show({ data: { ...data, cells } }, locale)
    assert.deepEqual(titles(view), ['리더', '어려운 일', '보통 일', '빠른 일', '아주 간단한 일'])
    assert.ok(view.find({ role: 'button', text: '다시 읽기' }))
    assert.match(card(view, '보통 일').text, /막히면 thyme \(무료\)/)
    await view.toggle(details(view))
    assert.match(item(view, 'sage').text, /cafe 한도의 제한을 받습니다\./)
    assert.match(card(view, '보통 일').text, /여유/)
    await usage(view)
    assert.match(card(view, 'bistro').text, /주간: 83% 남음 · 리셋/)
    assertClean(view)
    await view.unmount()
  }
  const view = await show({}, 'fr-FR')
  assert.deepEqual(titles(view), ['Leader', 'Normal'])
  assert.ok(view.find({ role: 'button', text: 'Read again' }))
})

test('gives each read error and usage problem in Korean above the tabs', async () => {
  const errors: [ReadError, RegExp][] = [
    [{ kind: 'not_found', message: 'x' }, /명령을 찾지 못했습니다/],
    [{ kind: 'not_runnable', message: 'x' }, /실행할 수 없습니다/],
    [{ kind: 'timeout', message: 'x', value: 60 }, /60초 안에/],
    [{ kind: 'failed', message: 'x', value: 2 }, /종료 코드: 2/],
    [{ kind: 'failed', message: 'x' }, /중단되었습니다\./],
    [{ kind: 'bad_data', message: 'x', cause: 'too_much' }, /너무 많은 데이터/],
    [{ kind: 'bad_data', message: 'x', cause: 'unknown_schema' }, /모르는 데이터 형식/],
    [{ kind: 'bad_data', message: 'x' }, /올바르지 않습니다/]
  ]
  for (const [error, said] of errors) {
    const problems = [{ name: 'bistro', reason: 'too_old' }]
    const view = await show({ error, data: { ...data, problems } }, 'ko')
    assert.match(all(view), said)
    assert.match(all(view), /읽기 실패/)
    assert.match(all(view), /bistro.*너무 오래되었습니다/)
    assertClean(view)
    await view.unmount()
  }
})

test('writes usage problems in plain English, and an unknown code as it is', async () => {
  const problems = [
    { name: 'bistro', reason: 'too_old' },
    { name: 'cellar', reason: 'constructor' }
  ]
  const view = await show({ data: { ...data, problems } })
  assert.match(all(view), /The quota reading is too old\./)
  assert.match(all(view), /cellar: constructor"/)
  assert.ok(!all(view).includes('too_old'))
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
  assert.match(all(view), /Reading/)

  state = { ...good, error: { kind: 'timeout', message: 'modelier did not answer in 60 seconds.' } }
  await view.post('status.changed', {})
  assert.match(all(view), /did not answer in 60 seconds/)
  assert.match(all(view), /Old data, read/)
  assert.deepEqual(titles(view), ['Leader', 'Normal'])
  assertClean(view)
})

test('stays on the selected tab when a later read fails', async () => {
  let state: State = good
  const view = await open({ 'status.get': () => state })
  await usage(view)
  state = { ...good, error: { kind: 'failed', message: 'modelier stopped.' } }
  await view.post('status.changed', {})
  assert.equal(view.find({ type: 'Tabs' })?.props.value, 'usage')
  assert.deepEqual(titles(view), ['bistro'])
  assertClean(view)
})

test('tells how to install modelier and to set its path', async () => {
  const error = { kind: 'not_found' as const, message: 'The modelier command was not found.' }
  const view = await show({ data: null, leaders: null, readAt: null, error })
  assert.match(all(view), /pip install \./)
  assert.match(all(view), /command -v modelier/)
  assert.match(all(view), /setting \\"modelier command\\"/)
  assertClean(view)
})

test('says when the worker does not answer', async () => {
  const view = await open({
    'status.get': () => {
      throw hostError('unavailable')
    }
  })
  assert.match(all(view), /did not answer/)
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
  assert.ok(!all(view).includes('Reading'))
  assert.match(all(view), /Old data, read /)
  assert.match(all(view), /did not answer/)
  assert.ok(!JSON.stringify(button(view)).includes('"disabled":true'))
  assert.deepEqual(titles(view), ['Leader', 'Normal'])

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
  // One pool has all windows, so that the others each add one more card.
  const pools = numbered(LIMITS.pools, (i) => ({
    ...output.pools[0],
    pool: longest(i),
    plan: 'a'.repeat(24),
    grade: 'UNKNOWN',
    expiring: true,
    windows: numbered(i === 1 ? LIMITS.windows : 0, (j) => ({
      window: longest(j),
      used_pct: 50.5,
      resets_at: '2030-01-06T00:00:00Z'
    }))
  }))
  // Only the first cell has full lists: all cells with them are above the 1 MiB of the reader.
  const cells = numbered(LIMITS.cells, (i) => ({
    tier: longest(i),
    domain: longest(i),
    warnings: numbered(i === 1 ? LIMITS.warnings : 0, longest),
    primary: route(i),
    alternatives: numbered(i === 1 ? LIMITS.routes : 1, route),
    rejected: numbered(i === 1 ? LIMITS.routes : 1, (j) => ({
      route: longest(j),
      agent: longest(j),
      model: longest(j),
      reason: `vetoed_by_${longest(j)}`.slice(0, LIMITS.text)
    }))
  }))
  const problems = numbered(LIMITS.problems, (i) => ({ pool: longest(i), reason: longest(i) }))
  return { ...output, pools, cells, usage_problems: problems }
}

const longLeaders = numbered(LIMITS.routes + 1, (i) => ({
  route: longest(i),
  pool: longest(i),
  agent: longest(i),
  model: longest(i),
  effort: longest(i),
  grade: 'UNKNOWN'
}))

const error = { kind: 'failed' as const, message: 'modelier stopped with exit code 2.', value: 2 }

test('draws data at all limits, with open details', async () => {
  const raw = JSON.stringify(atLimits())
  assert.ok(Buffer.byteLength(raw) < 1024 * 1024, 'the reader takes this output')
  const full = parseStatus(raw)
  for (const locale of ['en', 'ko']) {
    const view = await show({ data: full, leaders: longLeaders, error }, locale)
    assertClean(view)
    assert.equal(view.findAll({ type: 'Collapsible' }).length, LIMITS.cells)
    await view.toggle(details(view))
    assertClean(view)
    assert.equal(view.findAll({ type: 'List' }).length, 4)
    await view.select({ type: 'Tabs' }, 'usage')
    assert.equal(cards(view).length, LIMITS.pools)
    assert.equal(view.findAll({ type: 'Progress' }).length, LIMITS.windows)
    assertClean(view)
    await view.unmount()
  }
})

test('draws all domains of one tier in one group, with open details', async () => {
  const full = parseStatus(JSON.stringify(atLimits()))
  const cells = full.cells.map((cell) => ({
    ...cell,
    tier: full.cells[0].tier,
    primary: full.cells[0].primary
  }))
  const view = await show({ data: { ...full, cells }, leaders: longLeaders, error })
  await view.toggle(details(view))
  assertClean(view)
  assert.equal(options(view).length, LIMITS.cells)
})

test('shows priority selection above the leader card, hides when null, and speaks Korean', async () => {
  const view = await show({ priority: 'balance' })
  const group = view.find({ label: 'Priority' })
  assert.ok(group)
  assert.equal(view.valueOf(group), 'balance')
  assert.deepEqual(group.props.options, [
    { value: 'performance', label: 'Performance', description: 'The best model first' },
    {
      value: 'balance',
      label: 'Balance',
      description: 'The model and the quota left count together'
    },
    { value: 'saving', label: 'Saving', description: 'Free models first' }
  ])
  const serialized = all(view)
  assert.ok(serialized.indexOf('"label":"Priority"') < serialized.indexOf('"title":"Leader"'))
  assertClean(view)
  await view.unmount()

  const ko = await show({ priority: 'saving' }, 'ko')
  const koGroup = ko.find({ label: '우선순위' })
  assert.ok(koGroup)
  assert.equal(ko.valueOf(koGroup), 'saving')
  assert.match(all(ko), /성능.*가장 좋은 모델 먼저/)
  assert.match(all(ko), /균형.*모델과 남은 사용량을 함께 봅니다/)
  assert.match(all(ko), /절약.*무료 모델 먼저/)
  assertClean(ko)
  await ko.unmount()

  const none = await show({ priority: null })
  assert.equal(none.find({ label: 'Priority' }), null)
  assert.deepEqual(titles(none), ['Leader', 'Normal'])
  assertClean(none)
})

test('disables priority selection while changing and reading, then shows new models', async () => {
  let state = good
  let finish: ((result: { state: State; ok: boolean }) => void) | undefined
  const view = await open({
    'status.get': () => state,
    'priority.set': () =>
      new Promise((resolve) => {
        finish = resolve
      })
  })
  const selecting = view.select({ label: 'Priority' }, 'saving')
  while (!finish) await new Promise((resolve) => setTimeout(resolve, 5))
  assert.equal(view.find({ label: 'Priority' })?.disabled, true)

  state = { ...good, priority: 'saving', loading: true }
  finish({ state, ok: true })
  await selecting
  assert.equal(view.find({ label: 'Priority' })?.props.value, 'saving')
  assert.equal(view.find({ label: 'Priority' })?.disabled, true)
  assert.match(all(view), /Reading/)

  state = {
    ...withCells([cellOf('standard', 'coding', 'grocer-free')]),
    priority: 'saving',
    loading: false
  }
  await view.post('status.changed', {})
  assert.equal(view.find({ label: 'Priority' })?.disabled, false)
  assert.match(card(view, 'Normal').text, /grocer \(free\)/)
  assertClean(view)
})

test('keeps the old priority and shows a short message when a change fails', async () => {
  for (const [locale, label, message] of [
    ['en', 'Priority', /Could not change the priority\./],
    ['ko', '우선순위', /우선순위를 바꾸지 못했습니다\./]
  ] as const) {
    const view = await open(
      {
        'status.get': { ...good, priority: 'balance' },
        'priority.set': { state: { ...good, priority: 'balance' }, ok: false }
      },
      locale
    )
    await view.select({ label }, 'saving')
    assert.equal(view.valueOf({ label }), 'balance')
    assert.equal(view.find({ label })?.disabled, false)
    assert.match(all(view), message)
    assertClean(view)
    await view.unmount()
  }
})
