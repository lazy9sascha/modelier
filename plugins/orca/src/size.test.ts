import { assert, test } from 'orca/testing'
import type { ScoresState, State } from './protocol.ts'
import { ANSWER_BYTES, answerBytes, fits, fitsScores, fitsState } from './size.ts'

test('counts a value as Orca does', () => {
  assert.equal(answerBytes('é작'), 5)
  assert.equal(answerBytes(1), 8)
  assert.equal(answerBytes(null), 1)
  assert.equal(answerBytes(true), 1)
  assert.equal(answerBytes([]), 8)
  assert.equal(answerBytes(['ab', 1]), 8 + 4 + 2 + 4 + 8)
  assert.equal(answerBytes({ key: 'ab', é: null }), 4 + 3 + 2 + (4 + 2 + 1))
})

test('keeps room for the state around the data', () => {
  assert.ok(fits('a'.repeat(ANSWER_BYTES - 1024)))
  assert.ok(!fits('a'.repeat(ANSWER_BYTES - 1023)))
  assert.ok(!fits('a'.repeat(ANSWER_BYTES / 2), 'a'.repeat(ANSWER_BYTES / 2)))
})

test('checks the complete state object against ANSWER_BYTES', () => {
  const base: State = {
    data: null,
    leaders: null,
    priority: 'balance',
    choices: null,
    choicesError: null,
    choiceWarnings: [],
    readAt: 0,
    error: null,
    loading: false
  }
  const overhead = answerBytes(base)
  const room = ANSWER_BYTES - overhead
  assert.ok(fitsState({ ...base, choiceWarnings: ['a'.repeat(room - 12)] }))
  assert.ok(!fitsState({ ...base, choiceWarnings: ['a'.repeat(room)] }))
})

test('checks the complete scores state against ANSWER_BYTES', () => {
  const base: ScoresState = { data: null, readAt: null, error: null, loading: false }
  const room = ANSWER_BYTES - answerBytes(base)
  assert.ok(fitsScores({ ...base, error: { kind: 'failed', message: 'a'.repeat(room - 40) } }))
  assert.ok(!fitsScores({ ...base, error: { kind: 'failed', message: 'a'.repeat(room) } }))
})
