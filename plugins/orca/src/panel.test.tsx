import {
  afterEach,
  assert,
  hostError,
  mockHost,
  mount,
  test,
  type TestPanel,
  type TreeSnapshot
} from 'orca/testing'
import { leaderOutput, output, scoresOutput } from './fixture.ts'
import * as module from './panel.tsx'
import {
  DOMAINS,
  type Cell,
  type ChoiceLists,
  type Pool,
  type ReadError,
  type Route,
  type ScoresState,
  type State
} from './protocol.ts'
import { LIMITS, parseLeaders, parseScores, parseStatus } from './status.ts'

const data = parseStatus(JSON.stringify(output))
const leaders = parseLeaders(JSON.stringify(leaderOutput))
const emptyChoices: ChoiceLists = { pins: [], avoid: [], limits: [], notes: [] }
const emptyScores: ScoresState = { data: null, readAt: null, error: null, loading: false }
const good: State = {
  data,
  leaders,
  priority: 'balance',
  choices: emptyChoices,
  choicesError: null,
  choiceWarnings: [],
  readAt: Date.now(),
  error: null,
  loading: false
}

let panel: TestPanel | undefined
afterEach(() => panel?.unmount())

async function open(requests: Record<string, unknown>, locale?: string): Promise<TestPanel> {
  const full = { 'scores.get': emptyScores, 'scores.read': emptyScores, ...requests }
  panel = await mount(module, { host: mockHost({ requests: full }), locale })
  return panel
}
const show = (state: Partial<State> = {}, locale?: string): Promise<TestPanel> =>
  open({ 'status.get': { ...good, ...state } }, locale)

function assertClean(view: TestPanel): void {
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.warnings, [])
  assert.deepEqual(view.refusals, [])
}

/** All that a person reads in the panel. */
const all = (view: TestPanel): string => JSON.stringify(view.tree())

const selectTab = (view: TestPanel, value: 'models' | 'usage' | 'settings' | 'rules') =>
  view.select({ type: 'Tabs' }, value)

/** Walks the drawn tree to collect every card Box and its folded text. */
function nodeText(node: TreeSnapshot | string): string {
  if (typeof node === 'string') return node
  const own = typeof node.props?.title === 'string' ? [node.props.title] : []
  const kids = (node.children ?? []).map(nodeText).filter(Boolean)
  return [...own, ...kids].join(' ').replace(/\s+/g, ' ').trim()
}

function boxes(view: TestPanel): { text: string; props: Record<string, unknown> }[] {
  const result: { text: string; props: Record<string, unknown> }[] = []
  const walk = (node: TreeSnapshot | string | null) => {
    if (!node || typeof node === 'string') return
    if (node.type === 'Box' && node.props?.background === 'card') {
      result.push({ text: nodeText(node), props: node.props })
    }
    for (const child of node.children ?? []) walk(child)
  }
  walk(view.tree())
  return result
}

/** The expand/collapse button of the tier rows. */
const detailButtons = (view: TestPanel) =>
  view
    .findAll({ type: 'IconButton' })
    .filter((btn) => btn.label !== 'Read again' && btn.label !== '다시 읽기')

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

test('draws the leader in one box and the tiers in one box with separators, without cards', async () => {
  const cells = ['trivial', 'standard', 'frontier'].map((tier) => cellOf(tier, 'coding', 'basil'))
  const view = await show({ data: { ...data, cells } })
  assert.equal(view.findAll({ type: 'Card' }).length, 0)
  assert.equal(boxes(view).length, 2)
  assert.equal(view.findAll({ type: 'Separator' }).length, 2)

  const leaderText = boxes(view)[0].text
  assert.match(leaderText, /Leader.*bistro-grand/)
  assert.match(leaderText, /Plenty/)
  assert.match(leaderText, /Effort high/)
  assert.match(leaderText, /Next: cellar-reserve/)

  const tiersText = boxes(view)[1].text
  assert.ok(tiersText.indexOf('Hard') < tiersText.indexOf('Normal'))
  assert.ok(tiersText.indexOf('Normal') < tiersText.indexOf('Tiny'))
  assertClean(view)
})

test('shows the model, pool, effort and grade of a tier row, and quota reason when blocked', async () => {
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
  const text = boxes(view)[1].text
  assert.match(text, /Normal.*Claude Opus 9\.1.*Go easy/)
  assert.match(text, /bistro · Effort medium/)
  assert.ok(!text.includes('Not used'))
  assertClean(view)

  await view.unmount()
  const blocked = await show({ data: { ...data, cells: [{ ...cells[0], primary: null }] } })
  const reason = boxes(blocked)[1].text
  assert.match(reason, /Not used: cafe-grand\. Pool cafe is RED and blocks it\./)
  assert.ok(!reason.includes('thyme'))
  assert.ok(!reason.includes('sage'))
  assertClean(blocked)
})

test('gives a rejection line only for the quota', async () => {
  const rejected = [{ route: 'a', agent: 'a', model: 'thyme', reason: 'excluded_vendor' }]
  const view = await show(withCells([cellOf('fast', 'coding', 'basil', { rejected })]))
  assert.ok(!all(view).includes('Not used'))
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
  const text = boxes(view)[1].text
  assert.match(text, /Hard.*basil/)
  assert.ok(!text.includes('sage'))
  assert.match(text, /Normal.*thyme/)
  assert.match(text, /Quick.*no model for coding/)
  assert.ok(!text.includes('mint'))
  assert.match(text, /Tiny.*No route is available\./)
  assertClean(view)
})

test('gives a tier that the plugin does not know its own row', async () => {
  const view = await show(withCells([cellOf('banquet', '*', 'basil')]))
  assert.match(boxes(view)[1].text, /banquet.*basil/)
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

test('opens a row without repeating primary, route IDs, or single-domain heading, and formats windows', async () => {
  const view = await show(withCells(several))
  assert.ok(!all(view).includes('Note for'))
  assert.equal(items(view).length, 0)

  await view.press({ label: 'Normal Details' })
  assert.equal(view.find({ label: 'Selected' }), null)
  assert.deepEqual(
    items(view)
      .slice(0, 2)
      .map((each) => each.label),
    ['Coding +2', 'Review']
  )
  assert.match(item(view, 'Review').text, /basil-2 \(free\) · Effort high/)
  assert.match(all(view), /Note for standard\/coding\./)
  // Heading shows when multiple domains share the selected group.
  assert.equal(view.find({ type: 'Heading' })?.text, 'Coding')

  // Switching to single-domain group omits the duplicate Heading.
  await view.press(item(view, 'Review'))
  assert.match(all(view), /Note for standard\/review\./)
  assert.equal(view.find({ type: 'Heading' }), null)
  assert.ok(!all(view).includes('grocer/basil-2-free'))
  assert.ok(!all(view).includes('cafe/grand'))
  assert.match(item(view, 'cellar-reserve').text, /Weekly 61% used/)
  assert.match(item(view, 'cafe-grand').text, /^cafe-grand The pool is RED\.$/)
  assert.equal(domains(view), null)

  await view.press({ label: 'Normal Hide details' })
  assert.ok(!all(view).includes('Note for'))
  assertClean(view)
})

test('selects the cell of the row, and then the domain that the user selects', async () => {
  const view = await show(withCells(several))
  await view.press({ label: 'Normal Details' })
  assert.deepEqual(
    options(view).map((option) => option.label),
    ['Coding', 'Writing', 'Other']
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
  await view.press({ label: 'Hard Details' })
  assert.match(all(view), /Note for frontier\/coding\./)
  // Only one task/domain in Hard, so no duplicate Heading.
  assert.equal(view.find({ type: 'Heading' }), null)

  await view.press({ label: 'Normal Details' })
  assert.match(all(view), /Note for standard\/coding\./)
  assert.ok(!all(view).includes('Note for frontier/coding.'))
  assert.equal(detailButtons(view)[0].label, 'Hard Details')
  assert.equal(detailButtons(view)[1].label, 'Normal Hide details')
  assertClean(view)
})

test('keeps the open row and the selected domain when a new read moves a cell', async () => {
  let state = withCells(several)
  const view = await open({ 'status.get': () => state })
  await view.press({ label: 'Normal Details' })
  await view.select({ label: 'Domain' }, 'standard/writing')

  state = withCells(
    several.map((cell) => (cell.domain === 'writing' ? { ...cell, primary: route('mint') } : cell))
  )
  await view.post('status.changed', {})
  assert.equal(detailButtons(view)[0].label, 'Normal Hide details')
  assert.match(all(view), /Note for standard\/writing\./)
  assert.equal(item(view, 'Writing').props.current, true)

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
  const text = boxes(view)[1].text
  assert.match(text, /grocer\/basil/)
  await view.press({ label: 'Normal Details' })
  assert.match(all(view), /market\/basil/)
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
  assert.match(boxes(view)[1].text, /DeepSeek V9\.1 Spark \(free\)/)
  assert.match(boxes(view)[0].text, /basil \(free\).*Next: basil$/)
  assert.ok(!view.find({ type: 'Badge', text: /free/i }))
  assertClean(view)
})

test('shows the ID auto with its agent on the rows and in the details', async () => {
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
  assert.match(boxes(view)[0].text, /auto \(cellar-cli\)/)
  assert.match(boxes(view)[1].text, /auto \(bistro-cli\)/)
  await view.press({ label: 'Normal Details' })
  for (const agent of ['cafe-cli', 'grocer-cli']) item(view, `auto (${agent})`)
  assertClean(view)
})

test('shows readable names of the services in all their places', async () => {
  const cells = [
    cellOf('standard', 'coding', 'basil', {
      alternatives: [route('mint', { reason: '5h 8%, weekly 17%; antigravity_3p: weekly 9%' })],
      rejected: [{ route: 'a', agent: 'a', model: 'sage', reason: 'vetoed_by_opencode_go' }]
    })
  ]
  const pools = [pool('antigravity_gemini', 'GREEN'), pool('cellar', 'GREEN')]
  const problems = [
    { name: 'minimax', reason: 'too_old' },
    { name: 'command 1', reason: 'command_failed' }
  ]
  const view = await show({ data: { pools, cells, problems } })
  // Usage problems live at the top of the Usage tab, not on Models.
  assert.ok(!all(view).includes('The quota reading is too old.'))
  await view.press({ label: 'Normal Details' })
  assert.match(all(view), /5-hour 8%, Weekly 17% used; Antigravity · Claude\/GPT: Weekly 9% used/)
  assert.match(item(view, 'sage').text, /Pool OpenCode Go is RED and blocks it\./)

  await selectTab(view, 'usage')
  assert.match(all(view), /MiniMax: The quota reading is too old\./)
  assert.match(all(view), /command 1: /)
  assert.deepEqual(
    boxes(view).map((box) => box.text.split(' ')[0]),
    ['Antigravity', 'cellar']
  )
  assert.deepEqual(bars(view)[0], ['Antigravity · Gemini Weekly', 83])
  assertClean(view)
})

test('says in Korean that a RED pool stopped a route', async () => {
  const said: [string, RegExp][] = [
    ['pool_RED', /제외: sage\. 한도에 걸렸어요\./],
    ['overflow_not_permitted', /한도에 걸렸고, 유료 추가 사용은 허용되지 않아요\./],
    ['vetoed_by_claude', /Claude 한도에 걸려서 막혔어요\./]
  ]
  for (const [reason, pattern] of said) {
    const rejected = [{ route: 'a', agent: 'a', model: 'sage', reason }]
    const view = await show(
      withCells([cellOf('fast', 'coding', 'basil', { primary: null, rejected })]),
      'ko'
    )
    assert.match(boxes(view)[1].text, pattern)
    assertClean(view)
    await view.unmount()
  }
})

test('hides the leader box without leaders, and says when none is available', async () => {
  const view = await show({ leaders: null })
  assert.equal(boxes(view).length, 1)
  assert.match(boxes(view)[0].text, /Normal/)
  assertClean(view)
  await view.unmount()

  const none = await show({ leaders: [] })
  assert.match(boxes(none)[0].text, /No leader is available\./)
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

test('uses the main pool and plan on model rows, usage blocks and rules sources', async () => {
  const raw = {
    ...output,
    pools: [
      { ...output.pools[0], plan: 'plus XL', source: 'orca' },
      { ...output.pools[0], pool: 'market', plan: 'club', source: 'program' },
      { ...output.pools[0], pool: 'grocer Free', plan: 'free', source: null }
    ]
  }
  const view = await show({
    data: parseStatus(JSON.stringify(raw)),
    leaders: [{ ...leaders[0], pool: 'market' }]
  })
  assert.match(boxes(view)[0].text, /market · Club/)
  assert.match(boxes(view)[1].text, /bistro · Plus XL/)
  await selectTab(view, 'usage')
  assert.match(boxes(view)[0].text, /bistro · Plus XL/)
  assert.match(boxes(view)[1].text, /market · Club/)
  assert.match(boxes(view)[2].text, /grocer Free/)
  await selectTab(view, 'rules')
  assert.match(boxes(view)[0].text, /Model scores and sources/)
  assert.match(boxes(view)[1].text, /bistro · Plus XL.*Orca/)
  assert.match(boxes(view)[1].text, /market · Club.*Your program/)
  assert.match(boxes(view)[1].text, /grocer Free.*No limit or no reading/)
  assertClean(view)
})

test('shows pool names with an older status without plans', async () => {
  const view = await show()
  assert.match(boxes(view)[0].text, /bistro · Effort high/)
  assert.match(boxes(view)[1].text, /bistro · Effort high/)
  await selectTab(view, 'usage')
  assert.match(boxes(view)[0].text, /^bistro/)
  assertClean(view)
})

test('shows a compact block for each pool with percentage left, RED pools last, and problems at top', async () => {
  const windows = [
    { window: '5h', usedPct: -5, resetsAt: null },
    { window: 'weekly', usedPct: 130, resetsAt: null },
    { window: 'monthly', usedPct: 16.6, resetsAt: Date.now() + 3_600_000 },
    { window: 'chat', usedPct: 20, resetsAt: null },
    { window: 'completions', usedPct: 10, resetsAt: null },
    { window: 'daily', usedPct: null, resetsAt: null }
  ]
  const pools = [
    pool('cafe', 'RED'),
    pool('bistro', 'GREEN', { windows }),
    pool('grocer', 'GREEN', { unmetered: true, windows: [] }),
    pool('cellar', 'UNKNOWN', { windows: [] })
  ]
  const view = await show({
    data: { ...data, pools, problems: [{ name: 'bistro', reason: 'too_old' }] }
  })
  await selectTab(view, 'usage')
  assert.equal(view.findAll({ type: 'Callout' }).length, 1)
  assert.match(view.find({ type: 'Callout' })!.text, /The quota reading is too old\./)
  assert.equal(boxes(view).length, 4)
  assert.match(boxes(view)[0].text, /^bistro/)
  assert.match(boxes(view)[1].text, /^grocer/)
  assert.match(boxes(view)[2].text, /^cellar/)
  assert.match(boxes(view)[3].text, /^cafe/)
  assert.deepEqual(bars(view), [
    ['bistro 5-hour', 100],
    ['bistro Weekly', 0],
    ['bistro Monthly', 83],
    ['bistro Chat', 80],
    ['bistro Completions', 90],
    ['cafe Weekly', 83]
  ])
  const text = boxes(view)[0].text
  assert.match(text, /5-hour: 100% left/)
  assert.match(text, /Weekly: 0% left/)
  assert.match(text, /Monthly: 83% left · resets/)
  assert.match(text, /Chat: 80% left/)
  assert.match(text, /Completions: 90% left/)
  assert.match(text, /daily: unknown/)
  assert.match(boxes(view)[1].text, /No limit/)
  assert.match(boxes(view)[2].text, /Unknown.*unknown/)
  assert.match(boxes(view)[3].text, /Stop/)
  assertClean(view)
  await view.unmount()

  const koView = await show({ data: { ...data, pools: [pool('bistro', 'GREEN', { windows })] } }, 'ko')
  await selectTab(koView, 'usage')
  assert.match(boxes(koView)[0].text, /채팅: 80% 남음/)
  assert.match(boxes(koView)[0].text, /자동 완성: 90% 남음/)
  assertClean(koView)
})

test('shows each grade in words and with a tone, also for an expiring pool', async () => {
  const grades = ['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN']
  const pools = [
    ...grades.map((grade) => pool(grade.toLowerCase(), grade)),
    pool('soon', 'GREEN', { expiring: true }),
    pool('late', 'AMBER', { expiring: true })
  ]
  const view = await show({ data: { ...data, pools } })
  await selectTab(view, 'usage')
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
  assert.match(boxes(view)[5].text, /Resets soon/)
  assertClean(view)
})

test('speaks Korean for ko and ko-* across all four tabs in -요 style and readable Korean domains', async () => {
  for (const locale of ['ko', 'ko-KR']) {
    const cells = [
      cellOf('frontier', 'coding', 'basil', {
        warnings: ['참고 메시지'],
        alternatives: [route('thyme-free', { reason: '5h 8%, weekly 17%' })],
        rejected: [{ route: 'a', agent: 'a', model: 'sage', reason: 'limited_by_cafe' }]
      }),
      cellOf('standard', 'agentic', 'basil'),
      cellOf('fast', 'review', 'basil'),
      cellOf('trivial', '*', 'basil')
    ]
    const view = await show(
      {
        data: { ...data, cells },
        choices: {
          pins: [{ id: 'p1', route: 'bistro/petit', tiers: ['standard'] }],
          avoid: [],
          limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stopAt: 80 }],
          notes: [{ id: 'n1', text: '메모 테스트' }]
        }
      },
      locale
    )
    assert.deepEqual(
      view.findAll({ type: 'Tab' }).map((t) => t.label),
      ['배정', '사용량', '설정', '기준']
    )
    assert.ok(view.find({ role: 'button', label: '다시 읽기' }))
    const tiersText = boxes(view)[1].text
    for (const label of ['어려운 일', '보통 일', '빠른 일', '간단한 일']) {
      assert.ok(tiersText.includes(label))
    }
    const tierBoxes: TreeSnapshot[] = []
    const collectTierBoxes = (node: TreeSnapshot | string | null) => {
      if (!node || typeof node === 'string') return
      if (node.type === 'Box' && node.props?.shrink === false) tierBoxes.push(node)
      for (const child of node.children ?? []) collectTierBoxes(child)
    }
    collectTierBoxes(view.tree())
    for (const label of ['어려운 일', '보통 일', '빠른 일', '간단한 일']) {
      const holder = tierBoxes.find((box) => nodeText(box) === label)
      assert.ok(holder, `tier ${label} must sit in Box shrink={false}`)
      const child = (holder.children?.[0] ?? null) as TreeSnapshot | null
      assert.equal(child?.type, 'Text')
      assert.equal(child?.props?.truncate, true)
    }
    await view.press({ label: '어려운 일 자세히' })
    const openText = all(view)
    assert.equal(view.find({ type: 'Heading' }), null)
    assert.ok(!openText.includes('frontier/'))
    assert.ok(!openText.includes('"coding"'))
    assert.ok(!openText.includes('bistro/petit'))
    assert.match(openText, /막히면/)
    assert.match(openText, /빠진 모델/)
    assert.match(item(view, 'thyme (무료)').text, /5시간 8%, 주간 17% 사용/)
    assert.match(item(view, 'sage').text, /cafe 한도의 제한을 받아요\./)

    await selectTab(view, 'usage')
    assert.match(boxes(view)[0].text, /주간: 83% 남음 · 리셋/)

    await selectTab(view, 'settings')
    assert.match(all(view), /먼저 쓸 모델.*보통 일/)
    assert.match(all(view), /안 쓸 모델.*없음/)
    assert.match(all(view), /한도.*80%에서 멈춤/)
    assert.match(all(view), /메모.*메모 테스트/)
    assert.match(all(view), /먼저 쓰기.*안 쓰기.*한도 정하기/)
    assert.match(all(view), /어떤 일에.*모든 일/)

    await selectTab(view, 'rules')
    const rulesText = all(view)
    assert.match(rulesText, /사용량을 가져오는 곳/)
    assert.match(rulesText, /상태 기준/)
    assert.match(rulesText, /여유.*60% 미만/)
    assert.match(rulesText, /아껴 쓰기.*60%~85%/)
    assert.match(rulesText, /멈춤.*85% 초과/)
    assert.match(rulesText, /남은 기간에 비해 많이 썼으면 더 일찍 \\"아껴 쓰기\\"가 돼요\./)
    assert.match(
      rulesText,
      /하루에 쓸 양: 주간 한도의 14\.3%까지\. 넘으면 순서가 밀려요 \(\\"성능\\" 빼고\)\./
    )
    assert.match(rulesText, /주간 한도가 16시간 이하 남았으면 98%까지 쓸 수 있어요\./)
    assert.match(
      rulesText,
      /한도가 찼거나 사용량을 모르면 보통 고르지 않아요\./
    )
    assert.match(
      rulesText,
      /이 점수는 참고용이고, 모델 순서는 정책이 정해요\./
    )
    assert.match(rulesText, /Claude Code에서 한도가 찬 모델로 시작하면 알려만 줘요\./)
    assertClean(view)
    await view.unmount()
  }
  const view = await show({}, 'fr-FR')
  assert.deepEqual(
    view.findAll({ type: 'Tab' }).map((t) => t.label),
    ['Models', 'Usage', 'Settings', 'Rules']
  )
  assert.ok(view.find({ role: 'button', label: 'Read again' }))
})

test('translates all 12 domain names into Korean and English', async () => {
  const domainsList: [string, string, string][] = [
    ['coding', '코딩', 'Coding'],
    ['agentic', '에이전트 작업', 'Agentic'],
    ['reasoning', '추론', 'Reasoning'],
    ['planning', '계획', 'Planning'],
    ['review', '검토', 'Review'],
    ['writing', '글쓰기', 'Writing'],
    ['knowledge', '지식', 'Knowledge'],
    ['korean', '한국어', 'Korean'],
    ['visual', '이미지', 'Visual'],
    ['classification', '분류', 'Classification'],
    ['general', '일반', 'General'],
    ['*', '그 밖', 'Other']
  ]
  const cells = domainsList.map(([d]) => cellOf('standard', d, `m-${d}`))
  for (const [locale, idx] of [
    ['ko', 1],
    ['en', 2]
  ] as const) {
    const view = await show({ data: { ...data, cells } }, locale)
    await view.press(detailButtons(view)[0])
    const text = all(view)
    for (const row of domainsList) {
      assert.ok(text.includes(row[idx]), `${locale}: ${row[idx]}`)
    }
    assertClean(view)
    await view.unmount()
  }
})

test('gives each read error above tabs and usage problem in Korean on usage tab', async () => {
  const errors: [ReadError, RegExp][] = [
    [{ kind: 'not_found', message: 'x' }, /명령을 찾지 못했어요/],
    [{ kind: 'not_runnable', message: 'x' }, /실행할 수 없어요/],
    [{ kind: 'timeout', message: 'x', value: 60 }, /60초 안에/],
    [{ kind: 'failed', message: 'x', value: 2 }, /종료 코드: 2/],
    [{ kind: 'failed', message: 'x' }, /멈췄어요\./],
    [{ kind: 'bad_data', message: 'x', cause: 'too_much' }, /너무 많은 데이터/],
    [{ kind: 'bad_data', message: 'x', cause: 'unknown_schema' }, /모르는 데이터 형식/],
    [{ kind: 'bad_data', message: 'x' }, /올바르지 않아요/]
  ]
  for (const [error, said] of errors) {
    const problems = [{ name: 'bistro', reason: 'too_old' }]
    const view = await show({ error, data: { ...data, problems } }, 'ko')
    assert.match(all(view), said)
    assert.match(all(view), /읽기 실패/)
    await selectTab(view, 'usage')
    assert.match(all(view), /bistro.*너무 오래됐어요/)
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
  await selectTab(view, 'usage')
  assert.match(all(view), /The quota reading is too old\./)
  assert.match(all(view), /cellar: constructor"/)
  assert.ok(!all(view).includes('too_old'))
  assertClean(view)
})

test('reads again on the refresh IconButton and when the worker says that the data changed', async () => {
  let state: State = good
  let reads = 0
  const view = await open({
    'status.get': () => state,
    'status.read': () => {
      reads += 1
      return { ...state, loading: true }
    }
  })
  await view.press({ label: 'Read again' })
  assert.equal(reads, 1)
  assert.match(all(view), /Reading/)

  state = { ...good, error: { kind: 'timeout', message: 'modelier did not answer in 60 seconds.' } }
  await view.post('status.changed', {})
  assert.match(all(view), /did not answer in 60 seconds/)
  assert.match(all(view), /Old data, read/)
  assertClean(view)
})

test('stays on the selected tab when a later read fails or new data arrives', async () => {
  let state: State = good
  const view = await open({ 'status.get': () => state })
  for (const name of ['usage', 'settings', 'rules'] as const) {
    await selectTab(view, name)
    state = { ...good, error: { kind: 'failed', message: 'modelier stopped.' } }
    await view.post('status.changed', {})
    assert.equal(view.find({ type: 'Tabs' })?.props.value, name)
    assertClean(view)
  }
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

const refreshButton = (view: TestPanel) => view.find({ role: 'button', label: 'Read again' })

test('frees the refresh button and keeps the old data after the worker fails to answer', async () => {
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
  await view.press({ label: 'Read again' })
  await view.post('status.changed', {})
  assert.ok(!all(view).includes('Reading'))
  assert.match(all(view), /Old data, read /)
  assert.match(all(view), /did not answer/)
  assert.equal(refreshButton(view)?.disabled, false)

  await view.press({ label: 'Read again' })
  assert.equal(reads, 2)
  assert.deepEqual(view.errors, [])
})

test('shows priority horizontally with one description line, hides when null, and speaks Korean', async () => {
  const view = await show({ priority: 'balance' })
  const group = view.find({ label: 'Priority' })
  assert.ok(group)
  assert.equal(group.props.orientation, 'horizontal')
  assert.equal(group.props.labelHidden, true)
  assert.equal(view.valueOf(group), 'balance')
  assert.deepEqual(group.props.options, [
    { value: 'performance', label: 'Performance' },
    { value: 'balance', label: 'Balance' },
    { value: 'saving', label: 'Saving' }
  ])
  assert.match(all(view), /The model and the quota left count together/)
  assert.ok(!all(view).includes('The best model first'))
  assert.ok(!all(view).includes('Free models first'))
  assertClean(view)
  await view.unmount()

  const ko = await show({ priority: 'saving' }, 'ko')
  const koGroup = ko.find({ label: '우선순위' })
  assert.ok(koGroup)
  assert.equal(ko.valueOf(koGroup), 'saving')
  assert.match(all(ko), /무료 모델 먼저/)
  assert.ok(!all(ko).includes('가장 좋은 모델 먼저'))
  assertClean(ko)
  await ko.unmount()

  const none = await show({ priority: null })
  assert.equal(none.find({ label: 'Priority' }), null)
  assert.equal(boxes(none).length, 2)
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
  assert.match(boxes(view)[1].text, /grocer \(free\)/)
  assertClean(view)
})

test('keeps the old priority and shows a short message when a change fails', async () => {
  for (const [locale, label, message] of [
    ['en', 'Priority', /Could not change the priority\./],
    ['ko', '우선순위', /우선순위를 바꾸지 못했어요\./]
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

test('handles Settings groups, duplicate pin guard, limit replace, warnings, and full-item remove confirmation', async () => {
  const richData = {
    ...data,
    pools: [
      ...data.pools,
      {
        pool: 'cafe',
        plan: 'pro',
        source: 'program',
        grade: 'AMBER',
        expiring: false,
        unmetered: false,
        windows: [{ window: '5h', usedPct: 50, resetsAt: null }]
      }
    ],
    cells: [
      ...data.cells,
      cellOf('frontier', 'coding', 'grocer-free', {
        primary: route('grocer-free', { route: 'grocer/free' })
      })
    ]
  }
  const initialChoices: ChoiceLists = {
    pins: [
      {
        id: 'p1',
        route: 'bistro/petit',
        tiers: ['standard'],
        domains: [...DOMAINS],
        effort: 'high',
        note: 'Fast'
      }
    ],
    avoid: [
      { id: 'a1', target: 'vendor', name: 'cafe', note: 'Slow' },
      { id: 'a2', target: 'pool', name: 'bistro' }
    ],
    limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stopAt: 80 }],
    notes: [{ id: 'n1', text: 'Note 1' }]
  }
  let state: State = { ...good, data: richData, choices: initialChoices }
  const calls: [string, unknown][] = []
  const view = await open({
    'status.get': () => state,
    'choices.pin': (input) => {
      calls.push(['pin', input])
      return { state, ok: true }
    },
    'choices.avoid': (input) => {
      calls.push(['avoid', input])
      return {
        state: {
          ...state,
          choiceWarnings: ['no route is left for: standard/writing', 'no leader is left', 'custom notice']
        },
        ok: true
      }
    },
    'choices.limit': (input) => {
      calls.push(['limit', input])
      return { state, ok: true }
    },
    'choices.remove': (input) => {
      calls.push(['remove', input])
      return { state, ok: true }
    }
  })

  await selectTab(view, 'settings')
  // Present settings come before the Add setting form.
  const serialized = all(view)
  assert.ok(serialized.indexOf('Preferred models') < serialized.indexOf('Add setting'))

  // Existing pin for bistro/petit + standard (even with all 11 domains listed) disables Add.
  await view.select({ label: 'For task level' }, 'standard')
  assert.equal(view.find({ role: 'button', text: 'Add' })?.disabled, true)
  assert.match(all(view), /Already saved\./)

  // Selecting a non-pinned model enables Add.
  await view.select({ label: 'Model' }, 'grocer/free')
  await view.select({ label: 'For task level' }, 'frontier')
  await view.press({ role: 'button', text: 'Add' })
  assert.deepEqual(calls[0], ['pin', { route: 'grocer/free', tier: 'frontier' }])

  // Switch to Do not use (all tasks), and verify action warnings appear in one callout.
  await view.select({ label: 'Type' }, 'avoid')
  await view.select({ label: 'For task level' }, '__all__')
  await view.press({ role: 'button', text: 'Add' })
  assert.deepEqual(calls[1], ['avoid', { route: 'grocer/free', tier: null }])
  const notice = view.find({ type: 'Callout' })
  assert.ok(notice)
  assert.match(notice.text, /No model is left for: Normal · Writing/)
  assert.match(notice.text, /No leader is left\./)
  assert.match(notice.text, /custom notice/)

  // Switch to Set limit: existing limit for bistro + weekly turns button into "Replace".
  await view.select({ label: 'Type' }, 'limit')
  assert.ok(view.find({ role: 'button', text: 'Replace' }))
  await view.type({ label: 'Stop at (%)' }, '101', { replace: true })
  await view.press({ role: 'button', text: 'Replace' })
  assert.equal(calls.length, 2)
  assert.match(all(view), /Enter a percentage from 1 to 100\./)

  // Switching pool to cafe (no limit yet) turns button back to "Add".
  await view.select({ label: 'Pool' }, 'cafe')
  assert.equal(view.valueOf({ label: 'Window' }), '5h')
  await view.type({ label: 'Stop at (%)' }, '75', { replace: true })
  await view.press({ role: 'button', text: 'Add' })
  assert.deepEqual(calls[2], ['limit', { pool: 'cafe', window: '5h', stopAt: 75 }])

  // Multiple limits for same pool+window refuse replacement.
  state = {
    ...state,
    choices: {
      ...initialChoices,
      limits: [
        { id: 'l1', pool: 'bistro', window: 'weekly', stopAt: 80 },
        { id: 'l2', pool: 'bistro', window: 'weekly', stopAt: 70 }
      ]
    }
  }
  await view.post('status.changed', {})
  await view.select({ label: 'Pool' }, 'bistro')
  assert.match(all(view), /Multiple limits exist for this window\. Delete one first\./)
  assert.equal(view.find({ role: 'button', text: 'Add' })?.disabled, true)

  // Finding 1: arming Remove on n1, then replacing n1 externally cancels Confirm.
  await view.press({ testId: 'remove-n1' })
  assert.equal(view.find({ testId: 'remove-n1' })?.text, 'Confirm')
  state = {
    ...state,
    choices: { ...state.choices!, notes: [{ id: 'n1', text: 'Note 2 (replaced)' }] }
  }
  await view.post('status.changed', {})
  assert.equal(view.find({ testId: 'remove-n1' })?.text, 'Remove')

  // Pressing again re-arms, and second press sends full item.
  await view.press({ testId: 'remove-n1' })
  assert.equal(view.find({ testId: 'remove-n1' })?.text, 'Confirm')
  await view.press({ testId: 'remove-n1' })
  assert.deepEqual(calls[3], ['remove', { item: { id: 'n1', text: 'Note 2 (replaced)' } }])
  assertClean(view)
})

test('shows one line when all choice groups are empty, keeps last choices on read error, and shows null error', async () => {
  for (const [locale, emptyMsg] of [
    ['en', 'No settings yet. Add one below.'],
    ['ko', '아직 정한 게 없어요. 아래에서 추가하세요.']
  ] as const) {
    const view = await show({ choices: emptyChoices }, locale)
    await selectTab(view, 'settings')
    assert.equal(boxes(view).length, 1)
    assert.ok(all(view).includes(emptyMsg))
    assertClean(view)
    await view.unmount()
  }

  // Finding 7: failed choices read keeps last good choices, shows short notice, and locks mutations.
  let keptState: State = {
    ...good,
    choices: { ...emptyChoices, notes: [{ id: 'n1', text: 'Keep' }] },
    choicesError: null
  }
  const failedView = await open({
    'status.get': () => keptState,
    'choices.remove': () => ({ state: keptState, ok: false })
  })
  await selectTab(failedView, 'settings')
  // Arm removal of n1, then receive choicesError: confirmation cancels and buttons disable.
  await failedView.press({ testId: 'remove-n1' })
  assert.equal(failedView.find({ testId: 'remove-n1' })?.text, 'Confirm')
  keptState = { ...keptState, choicesError: { kind: 'failed', message: 'modelier stopped.' } }
  await failedView.post('status.changed', {})
  assert.match(all(failedView), /Could not read settings\. Showing the last saved values\./)
  assert.equal(failedView.find({ testId: 'remove-n1' })?.text, 'Remove')
  assert.equal(failedView.find({ testId: 'remove-n1' })?.disabled, true)
  assert.equal(failedView.find({ role: 'button', text: 'Add' })?.disabled, true)
  assert.match(all(failedView), /Keep/)
  assertClean(failedView)
  await failedView.unmount()

  // Failed removal shows short error message when choices are fresh.
  const freshFail = await open({
    'status.get': { ...good, choices: { ...emptyChoices, notes: [{ id: 'n1', text: 'Keep' }] } },
    'choices.remove': {
      state: { ...good, choices: { ...emptyChoices, notes: [{ id: 'n1', text: 'Keep' }] } },
      ok: false
    }
  })
  await selectTab(freshFail, 'settings')
  await freshFail.press({ testId: 'remove-n1' })
  await freshFail.press({ testId: 'remove-n1' })
  assert.match(all(freshFail), /Could not update settings\./)
  assertClean(freshFail)
  await freshFail.unmount()

  // Case 6: if no choices were ever read, show only "Could not read settings." / "설정을 읽지 못했어요."
  for (const [locale, expected] of [
    ['en', 'Could not read settings.'],
    ['ko', '설정을 읽지 못했어요.']
  ] as const) {
    const unavailable = await show(
      { choices: null, choicesError: { kind: 'failed', message: 'x' } },
      locale
    )
    await selectTab(unavailable, 'settings')
    const txt = all(unavailable)
    assert.ok(txt.includes(expected))
    assert.ok(!txt.includes('last saved'))
    assert.ok(!txt.includes('마지막으로'))
    assertClean(unavailable)
    await unavailable.unmount()
  }
})

test('caps Model Select options at 500 when status has more than 500 routes', async () => {
  const cells = Array.from({ length: 11 }, (_, c) =>
    cellOf('standard', `d${c}`, `m-${c}`, {
      primary: null,
      rejected: Array.from({ length: 50 }, (_, r) => ({
        route: `r-${c}-${r}`,
        agent: 'bistro-cli',
        model: `m-${c}-${r}`,
        reason: 'pool_RED'
      }))
    })
  )
  const view = await show({ data: { ...data, cells } })
  await selectTab(view, 'settings')
  const modelSelect = view.find({ label: 'Model' })
  assert.ok(modelSelect)
  assert.equal((modelSelect.props.options as unknown[]).length, 500)
  assertClean(view)
})

test('shows sources, three grade badge rows including red=100, and hides missing parts', async () => {
  const rich = {
    ...data,
    pools: [
      { ...data.pools[0], pool: 'a', source: 'orca' },
      { ...data.pools[0], pool: 'b', source: 'program' },
      { ...data.pools[0], pool: 'c', source: 'openrouter' },
      { ...data.pools[0], pool: 'd', source: 'deepseek' },
      { ...data.pools[0], pool: 'e', source: null }
    ],
    rules: {
      amber: 60,
      red: 85,
      dailyPct: 14.3,
      expiringHours: 16,
      expiringMaxPct: 98,
      quietHours: [0, 8] as [number, number],
      timezone: 'Asia/Seoul',
      mode: 'block' as const
    }
  }
  const view = await show({ data: rich })
  await selectTab(view, 'rules')
  const fullText = all(view)
  assert.match(fullText, /Where the quota comes from/)
  assert.match(fullText, /Orca/)
  assert.match(fullText, /Your program/)
  assert.match(fullText, /OpenRouter API/)
  assert.match(fullText, /DeepSeek API/)
  assert.match(fullText, /No limit or no reading/)

  const badges = view
    .findAll({ type: 'Badge' })
    .map((badge) => [badge.text, badge.props.tone])
  assert.deepEqual(badges, [
    ['Plenty', 'success'],
    ['Go easy', 'warning'],
    ['Stop', 'danger']
  ])
  assert.match(fullText, /below 60%/)
  assert.match(fullText, /60%–85%/)
  assert.match(fullText, /above 85%/)
  assert.match(fullText, /Heavy use for the time left moves a pool to \\"Go easy\\" sooner\./)
  assert.match(
    fullText,
    /Daily share: up to 14\.3% of weekly quota\. Going over lowers priority \(except Performance\)\./
  )
  assert.match(fullText, /Resets soon: weekly limit stays available up to 98% with 16h or less left\./)
  assert.match(fullText, /Hours not counted: 00:00–08:00 \(Asia\/Seoul\)/)
  assert.match(fullText, /In Claude Code, starting with a full-quota model is blocked\./)
  assert.match(fullText, /Full or unknown pools are usually skipped\./)
  assert.match(fullText, /These scores are a reference, and your policy sets the order of the models\./)
  assert.deepEqual(
    view.findAll({ type: 'Link' }).map((link) => link.props.href),
    ['https://arena.ai', 'https://epoch.ai/benchmarks', 'https://artificialanalysis.ai']
  )
  assertClean(view)
  await view.unmount()

  // When red is 100 or expiring_max_pct is 100, Stop starts from 100% and expiring says below 100%.
  const red100En = await show({
    data: { ...data, rules: { amber: 60, red: 100, expiringHours: 16, expiringMaxPct: 100 } }
  })
  await selectTab(red100En, 'rules')
  assert.match(all(red100En), /60% to below 100%/)
  assert.match(all(red100En), /from 100%/)
  assert.match(all(red100En), /weekly limit stays available below 100% with 16h or less left\./)
  assertClean(red100En)
  await red100En.unmount()

  const red100Ko = await show(
    { data: { ...data, rules: { amber: 60, red: 100, expiringHours: 16, expiringMaxPct: 100 } } },
    'ko'
  )
  await selectTab(red100Ko, 'rules')
  assert.match(all(red100Ko), /60%부터 100% 미만/)
  assert.match(all(red100Ko), /100%부터/)
  assert.match(all(red100Ko), /주간 한도가 16시간 이하 남았으면 100% 미만까지 쓸 수 있어요\./)
  assertClean(red100Ko)
  await red100Ko.unmount()

  // Older status without `source` or `rules` hides those sections while keeping selection & scores.
  const { source: _source, ...poolWithoutSource } = data.pools[0]
  const { rules: _rules, ...dataWithoutRules } = data
  const older = await show({
    data: {
      ...dataWithoutRules,
      pools: [poolWithoutSource]
    }
  })
  await selectTab(older, 'rules')
  const olderText = all(older)
  assert.ok(!olderText.includes('Where the quota comes from'))
  assert.ok(!olderText.includes('What the grades mean'))
  assert.match(olderText, /How a model is selected/)
  assert.match(olderText, /Model scores and sources/)
  assertClean(older)
  await older.unmount()

  // Partial rules show only present fields, and null quiet_hours says none.
  const partial = await show({
    data: {
      ...data,
      rules: { quietHours: null, mode: 'warn' }
    }
  })
  await selectTab(partial, 'rules')
  const partialText = all(partial)
  assert.match(partialText, /Hours not counted: none/)
  assert.match(partialText, /In Claude Code, starting with a full-quota model shows a warning only\./)
  assert.ok(!partialText.includes('Daily share'))
  assertClean(partial)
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
  // One pool has all windows, so that the others each add one more block.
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

const maxChoices: ChoiceLists = {
  pins: numbered(LIMITS.routes, (i) => ({ id: `p${i}`, route: longest(i), note: 'n'.repeat(LIMITS.note) })),
  avoid: numbered(LIMITS.routes, (i) => ({ id: `a${i}`, target: 'route', name: longest(i) })),
  limits: numbered(LIMITS.routes, (i) => ({ id: `l${i}`, pool: longest(i), window: 'weekly', stopAt: 80 })),
  notes: numbered(LIMITS.routes, (i) => ({ id: `n${i}`, text: 't'.repeat(LIMITS.note) }))
}

const error = { kind: 'failed' as const, message: 'modelier stopped with exit code 2.', value: 2 }

test('draws data at all limits across all four tabs', async () => {
  const raw = JSON.stringify(atLimits())
  assert.ok(Buffer.byteLength(raw) < 1024 * 1024, 'the reader takes this output')
  const full = parseStatus(raw)
  for (const locale of ['en', 'ko']) {
    const view = await show({ data: full, leaders: longLeaders, choices: maxChoices, error }, locale)
    assertClean(view)
    assert.equal(detailButtons(view).length, LIMITS.cells)
    await view.press(detailButtons(view)[0])
    assertClean(view)
    assert.equal(view.findAll({ type: 'List' }).length, 3)

    await selectTab(view, 'usage')
    assert.equal(boxes(view).length, LIMITS.pools)
    assert.equal(view.findAll({ type: 'Progress' }).length, LIMITS.windows)
    assertClean(view)

    await selectTab(view, 'settings')
    assert.equal(boxes(view).length, 5)
    assertClean(view)

    await selectTab(view, 'rules')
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
  await view.press(detailButtons(view)[0])
  assertClean(view)
  assert.equal(options(view).length, LIMITS.cells)
})

test('reads scores only when Rules tab opens, shows loading, retry on failure, and older modelier message', async () => {
  let reads = 0
  let scoreState: ScoresState = { data: null, readAt: null, error: null, loading: false }
  const view = await open({
    'status.get': good,
    'scores.get': () => scoreState,
    'scores.read': (input: unknown) => {
      reads += 1
      const force = (input as { force?: boolean } | undefined)?.force
      if (force) {
        scoreState = {
          data: parseScores(JSON.stringify(scoresOutput)),
          readAt: Date.now(),
          error: null,
          loading: false
        }
        return scoreState
      }
      scoreState = { data: null, readAt: null, error: null, loading: true }
      return scoreState
    }
  })

  // Opening Models tab never requests scores.
  assert.equal(reads, 0)

  // Opening Rules tab triggers scores.read and shows loading text.
  await selectTab(view, 'rules')
  assert.equal(reads, 1)
  assert.match(all(view), /Reading scores/)
  assert.deepEqual(
    view.findAll({ type: 'Link' }).map((link) => link.props.href),
    ['https://arena.ai', 'https://epoch.ai/benchmarks', 'https://artificialanalysis.ai']
  )

  // Normal failure shows short text, Try again button, and fallback links.
  scoreState = {
    data: null,
    readAt: null,
    error: { kind: 'failed', message: 'modelier stopped with exit code 2.', value: 2 },
    loading: false
  }
  await view.post('scores.changed', {})
  assert.match(all(view), /Could not read scores\./)
  assert.ok(view.find({ role: 'button', text: 'Try again' }))

  // Retry succeeds and shows the table.
  await view.press({ role: 'button', text: 'Try again' })
  assert.equal(reads, 2)
  assert.ok(view.find({ type: 'Table' }))

  // Older modelier needing --models keeps present text & links and tells user to update modelier.
  scoreState = {
    data: null,
    readAt: null,
    error: { kind: 'failed', message: 'old', value: 2, cause: 'needs_models' },
    loading: false
  }
  await view.post('scores.changed', {})
  assert.match(all(view), /Update modelier to see benchmark scores\./)
  assert.match(all(view), /These scores are a reference, and your policy sets the order of the models\./)
  assert.deepEqual(
    view.findAll({ type: 'Link' }).map((link) => link.props.href),
    ['https://arena.ai', 'https://epoch.ai/benchmarks', 'https://artificialanalysis.ai']
  )
  assert.equal(view.find({ role: 'button', text: 'Try again' }), null)
  assertClean(view)
})

test('draws sorted score table, dashes, no-public-score line, https source credits with local time, and Korean', async () => {
  const custom = {
    ...scoresOutput,
    models: [
      {
        agent: 'bistro-cli',
        model: 'claude-opus-9-1',
        status: 'rated',
        matches: {
          arena: { status: 'unrated', candidates: [] },
          epoch: { status: 'rated', candidates: [] },
          openrouter: { status: 'rated', candidates: [] }
        },
        scores: [
          {
            source: 'epoch',
            name: 'Claude Opus 9.1',
            effort: null,
            metric: 'capabilities_index',
            category: 'overall',
            value: 79.46,
            low: 75,
            high: 83,
            rank: 4,
            published: null,
            cost_usd: null
          },
          {
            source: 'openrouter',
            name: 'claude-opus-9-1',
            effort: null,
            metric: 'coding_agent_index',
            category: 'code',
            value: 58.5,
            low: null,
            high: null,
            rank: 2,
            published: null,
            cost_usd: null
          }
        ]
      },
      {
        agent: 'bistro-cli',
        model: 'bistro-mid',
        status: 'rated',
        matches: {
          arena: { status: 'rated', candidates: [] },
          epoch: { status: 'unrated', candidates: [] },
          openrouter: { status: 'unrated', candidates: [] }
        },
        scores: [
          {
            source: 'arena',
            name: 'Bistro Mid',
            effort: 'medium',
            metric: 'capability',
            category: 'code',
            value: 1200.2,
            low: 1190,
            high: 1210,
            rank: 8,
            published: '2030-01-01',
            cost_usd: null
          }
        ]
      },
      ...scoresOutput.models
    ]
  }
  const parsed = parseScores(JSON.stringify(custom))
  const ready: ScoresState = { data: parsed, readAt: Date.now(), error: null, loading: false }

  const view = await open(
    { 'status.get': good, 'scores.get': ready, 'scores.read': ready },
    'en'
  )
  await selectTab(view, 'rules')
  // Score box is the first box at the top of the Rules tab.
  assert.match(boxes(view)[0].text, /Model scores and sources/)
  assert.match(
    boxes(view)[0].text,
    /Code and Work are Arena scores\. AA is the Artificial Analysis coding index\. The rank is in parentheses\./
  )
  const table = view.find({ type: 'Table' })!
  assert.ok(table)
  assert.deepEqual(table.props.columns, [
    { key: 'model', label: 'Model', width: 'auto', minWidth: 'sm' },
    { key: 'arenaCode', label: 'Code', align: 'end', width: 'xs' },
    { key: 'arenaWork', label: 'Work', align: 'end', width: 'xs' },
    { key: 'epoch', label: 'Epoch', align: 'end', width: 'xs' },
    { key: 'aa', label: 'AA', align: 'end', width: 'xs' }
  ])
  // bistro-grand (1350.4) > bistro-mid (1200.2) > claude-opus-9-1 (no Arena) > bistro-petit (no Arena); cafe-grand has no score.
  assert.deepEqual(view.rowsOf(table), ['bistro-grand', 'bistro-mid', 'claude-opus-9-1', 'bistro-petit'])

  const tableRows = table.props.rows as { key: string; cells: Record<string, string> }[]
  assert.deepEqual(tableRows[0].cells, {
    model: 'bistro-grand · high',
    arenaCode: '1350 (1)',
    arenaWork: '1290 (2)',
    epoch: '81 (3)',
    aa: '61 (1)'
  })
  assert.deepEqual(tableRows[1].cells, {
    model: 'bistro-mid · medium',
    arenaCode: '1200 (8)',
    arenaWork: '-',
    epoch: '-',
    aa: '-'
  })
  assert.deepEqual(tableRows[2].cells, {
    model: 'Claude Opus 9.1',
    arenaCode: '-',
    arenaWork: '-',
    epoch: '79 (4)',
    aa: '59 (2)'
  })

  const text = all(view)
  assert.match(text, /No score found: cafe-grand/)
  assert.match(text, /CC BY 4\.0/)
  assert.match(text, /Artificial Analysis terms, credit required/)
  assert.deepEqual(
    view.findAll({ type: 'Link' }).map((link) => [link.text, link.props.href]),
    [
      ['Arena (LMArena)', 'https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset'],
      ['Epoch AI, Capabilities & benchmarking', 'https://epoch.ai/data/benchmark_data.zip'],
      [
        'Artificial Analysis (https://artificialanalysis.ai) through OpenRouter',
        'https://openrouter.ai/api/v1/models'
      ]
    ]
  )
  // Reference sentence appears after sources.
  assert.ok(text.indexOf('Artificial Analysis terms') < text.indexOf('These scores are a reference'))
  assertClean(view)
  await view.unmount()

  // Korean view & persisted Rules tab.
  const koView = await mount(module, {
    host: mockHost({ requests: { 'status.get': good, 'scores.get': ready, 'scores.read': ready } }),
    locale: 'ko',
    persisted: { plugin: { tab: 'rules' } }
  })
  assert.match(boxes(koView)[0].text, /모델 점수와 출처/)
  assert.match(
    boxes(koView)[0].text,
    /코딩과 업무는 Arena 점수, AA는 Artificial Analysis 코딩 점수예요\. 괄호 안은 순위예요\./
  )
  assert.deepEqual(
    (koView.find({ type: 'Table' })!.props.columns as { label: string }[]).map((c) => c.label),
    ['모델', '코딩', '업무', 'Epoch', 'AA']
  )
  assert.match(all(koView), /점수를 못 찾은 모델: cafe-grand/)
  assert.match(all(koView), /이 점수는 참고용이고, 모델 순서는 정책이 정해요\./)
  assertClean(koView)
  await koView.unmount()
})
