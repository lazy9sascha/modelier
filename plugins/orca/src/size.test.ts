import { assert, test } from 'orca/testing'
import { ANSWER_BYTES, answerBytes, fits } from './size.ts'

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
