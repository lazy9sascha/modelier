import { assert, test } from 'orca/testing'
import { isFree, modelNames } from './names.ts'

/** The names of `ids`, when they show in one list. */
const names = (...ids: string[]): string[] => ids.map(modelNames(ids))

test('gives a readable name to an ID that a rule knows in full', () => {
  assert.deepEqual(
    names(
      'claude-opus-9-1',
      'claude-haiku-9',
      'gpt-9.1-nova',
      'gpt-9',
      'bistro/claude-sonnet-9-2'
    ),
    ['Claude Opus 9.1', 'Claude Haiku 9', 'GPT-9.1 Nova', 'GPT-9', 'Claude Sonnet 9.2']
  )
})

test('shows an ID that no rule knows without its provider prefix', () => {
  assert.deepEqual(
    names(
      'bistro-petit',
      'grocer/market/greengrocer-v4.1-flash',
      'claude-opus-9-1-20300101',
      'claude-opus-9-1-preview',
      'gpt-9.1-nova-mini',
      'gpt-9-free'
    ),
    [
      'bistro-petit',
      'greengrocer-v4.1-flash',
      'claude-opus-9-1-20300101',
      'claude-opus-9-1-preview',
      'gpt-9.1-nova-mini',
      'gpt-9-free'
    ]
  )
})

test('never gives the same name to two different IDs', () => {
  assert.deepEqual(names('grocer/basil', 'market/basil', 'grocer/thyme'), [
    'grocer/basil',
    'market/basil',
    'thyme'
  ])
  assert.deepEqual(names('claude-opus-9-1', 'bistro/claude-opus-9-1'), [
    'claude-opus-9-1',
    'bistro/claude-opus-9-1'
  ])
  // A raw ID that is the readable name of a different ID.
  assert.deepEqual(names('Claude Opus 9.1', 'claude-opus-9-1'), [
    'Claude Opus 9.1',
    'claude-opus-9-1'
  ])
  // One ID two times is one model.
  assert.deepEqual(names('claude-opus-9-1', 'claude-opus-9-1'), [
    'Claude Opus 9.1',
    'Claude Opus 9.1'
  ])
})

test('knows a free model only by the end of its ID', () => {
  assert.ok(isFree('grocer/basil-free'))
  assert.ok(isFree('grocer:basil:free'))
  assert.ok(!isFree('grocer/free-basil'))
  assert.ok(!isFree('grocer/basil-freeze'))
})
