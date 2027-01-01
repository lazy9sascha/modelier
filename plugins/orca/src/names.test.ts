import { assert, test } from 'orca/testing'
import { fullName, modelNames, poolName, poolNames, reasonText } from './names.ts'

const on = (model: string, agent = 'bistro-cli') => ({ model, agent })

/** The names of `ids`, when they show in one list. */
function names(...ids: string[]): string[] {
  const models = ids.map((id) => on(id))
  return models.map(modelNames(models, 'free'))
}

test('gives a readable name to an ID that a rule knows in full', () => {
  assert.deepEqual(
    names(
      'claude-opus-9-1',
      'claude-haiku-9',
      'gpt-9.1-nova',
      'gpt-9',
      'bistro/claude-sonnet-9-2',
      'gemini-9-nova',
      'grok-9.7',
      'deepseek-v9.1-spark',
      'grocer/glm-9.3-spark',
      'glm-9.3'
    ),
    [
      'Claude Opus 9.1',
      'Claude Haiku 9',
      'GPT-9.1 Nova',
      'GPT-9',
      'Claude Sonnet 9.2',
      'Gemini 9 Nova',
      'Grok 9.7',
      'DeepSeek V9.1 Spark',
      'GLM 9.3 Spark',
      'GLM 9.3'
    ]
  )
})

test('gives a readable name to another ID that a rule knows in full', () => {
  assert.deepEqual(
    names(
      'gemini-pro-orchestrator',
      'gemini-pro-orchestrator-neon',
      'gemini-pro-orchestrator-argon',
      'step-5',
      'hy4-flash'
    ),
    [
      'Gemini Pro Orchestrator',
      'Gemini Pro Orchestrator (Neon)',
      'Gemini Pro Orchestrator (Argon)',
      'Step 5',
      'HY4 Flash'
    ]
  )
})

test('shows an ID with more words than a rule knows as it is', () => {
  const ids = [
    'gemini-pro-orchestrator-x',
    'gemini-pro-orchestrator-neon-x',
    'gemini-pro-orchestrator-argon-x',
    'step-5-flash',
    'hy4-flash-x'
  ]
  assert.deepEqual(names(...ids), ids)
})

test('shows an ID that no rule knows without its provider prefix', () => {
  const ids = [
    'bistro-petit',
    'claude-opus-9-1-20300101',
    'claude-opus-9-1-preview',
    'gpt-9.1-nova-mini',
    'gemini-9',
    'gemini-9-nova-lite',
    'grok-9-spark',
    'deepseek-v9',
    'glm-9.3-spark-mini',
    'automat'
  ]
  assert.deepEqual(names(...ids), ids)
  assert.deepEqual(names('grocer/market/greengrocer-v4.1-flash'), ['greengrocer-v4.1-flash'])
})

test('shows the full ID if the short name is empty', () => {
  assert.deepEqual(names('grocer/petit/', 'grocer/-free'), ['grocer/petit/', 'grocer/-free'])
})

test('says in the name that a model is free, only by the end of its ID', () => {
  assert.deepEqual(names('deepseek-v9.1-spark-free', 'deepseek-v9.1-spark'), [
    'DeepSeek V9.1 Spark (free)',
    'DeepSeek V9.1 Spark'
  ])
  assert.deepEqual(names('grocer/basil-free', 'grocer:thyme:free'), [
    'basil (free)',
    'grocer:thyme (free)'
  ])
  assert.deepEqual(names('free-basil', 'basil-freeze'), ['free-basil', 'basil-freeze'])
  const korean = modelNames([on('gpt-9-free')], '무료')
  assert.equal(korean(on('gpt-9-free')), 'GPT-9 (무료)')
})

test('shows the ID auto with its agent', () => {
  const models = [on('auto'), on('auto', 'cafe-cli'), on('grocer/auto', 'cafe-cli')]
  const name = modelNames(models, 'free')
  assert.deepEqual(models.map(name), [
    'auto (bistro-cli)',
    // The short name of the third model is the same, so both show in full.
    'auto (cafe-cli)',
    'grocer/auto (cafe-cli)'
  ])
  assert.equal(fullName(on('auto')), 'auto (bistro-cli)')
  assert.equal(fullName(on('basil')), 'basil')
})

test('never gives the same name to two different models', () => {
  assert.deepEqual(names('grocer/basil', 'market/basil', 'grocer/thyme'), [
    'grocer/basil',
    'market/basil',
    'thyme'
  ])
  assert.deepEqual(names('grocer/basil-free', 'market/basil:free'), [
    'grocer/basil-free',
    'market/basil:free'
  ])
  assert.deepEqual(names('claude-opus-9-1', 'bistro/claude-opus-9-1'), [
    'claude-opus-9-1',
    'bistro/claude-opus-9-1'
  ])
  // A raw ID that is the readable name of a different ID.
  assert.deepEqual(names('Claude Opus 9.1', 'claude-opus-9-1'), [
    '"Claude Opus 9.1"',
    'Claude Opus 9.1'
  ])
  // One ID two times is one model.
  assert.deepEqual(names('claude-opus-9-1', 'claude-opus-9-1'), [
    'Claude Opus 9.1',
    'Claude Opus 9.1'
  ])
})

test('gives each known service a readable name', () => {
  const ids = {
    claude: 'Claude',
    codex: 'Codex',
    grok: 'Grok',
    copilot: 'Copilot',
    minimax: 'MiniMax',
    kimi: 'Kimi',
    antigravity: 'Antigravity',
    antigravity_gemini: 'Antigravity · Gemini',
    antigravity_3p: 'Antigravity · Claude/GPT',
    opencode_go: 'OpenCode Go',
    opencode_free: 'OpenCode Free',
    bistro: 'bistro',
    constructor: 'constructor'
  }
  for (const [id, name] of Object.entries(ids)) assert.equal(poolName(id), name)
})

test('gives each pool in one list a readable name', () => {
  const ids = ['claude', 'codex', 'grok', 'bistro']
  assert.deepEqual(ids.map(poolNames(ids)), ['Claude', 'Codex', 'Grok', 'bistro'])
  assert.deepEqual(['codex', 'codex'].map(poolNames(['codex', 'codex'])), ['Codex', 'Codex'])
})

test('shows the full pool ID if its name is the name of a different ID', () => {
  const ids = ['codex', 'Codex']
  assert.deepEqual(ids.map(poolNames(ids)), ids)
})

test('names the services in the reason of a route', () => {
  assert.equal(
    reasonText('5h 8%, weekly 17%; opencode_go: weekly 3%; cellar: no reading'),
    '5h 8%, weekly 17%; OpenCode Go: weekly 3%; cellar: no reading'
  )
  assert.equal(reasonText('unmetered'), 'unmetered')
})

test('keeps an ID with a space different from the ID auto with its agent', () => {
  const models = [
    { model: 'auto', agent: 'cafe-cli' },
    { model: 'auto (cafe-cli)', agent: 'bistro-cli' }
  ]
  assert.deepEqual(models.map(modelNames(models, 'free')), ['auto (cafe-cli)', '"auto (cafe-cli)"'])
})
