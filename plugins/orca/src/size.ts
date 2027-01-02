// The rule of Orca for the size of the worker's answer to a panel. Above the limit Orca refuses the
// full answer, so the panel would have no data.
import type { ScoresState, State } from './protocol.ts'

export const ANSWER_BYTES = 1024 * 1024

/** Room for the state around the data and the leaders, also with an error. */
const AROUND_BYTES = 1024

/**
 * The bytes that Orca counts for a JSON value: the UTF-8 of each string and key, 8 for a number,
 * 1 for a boolean or null, 8 for a list, and 4 for each item and field.
 */
export function answerBytes(value: unknown): number {
  if (typeof value === 'string') return Buffer.byteLength(value)
  if (typeof value === 'number') return 8
  if (typeof value !== 'object' || value === null) return 1
  if (Array.isArray(value)) {
    return value.reduce((sum: number, item) => sum + 4 + answerBytes(item), 8)
  }
  return Object.entries(value).reduce(
    (sum, [key, item]) => sum + 4 + Buffer.byteLength(key) + answerBytes(item),
    0
  )
}

/** True if a state with these parts stays in the limit. */
export function fits(...parts: unknown[]): boolean {
  return parts.reduce((sum: number, part) => sum + answerBytes(part), AROUND_BYTES) <= ANSWER_BYTES
}

/** True if the complete `status.get` answer stays within Orca's limit. */
export function fitsState(state: State): boolean {
  return answerBytes(state) <= ANSWER_BYTES
}

/** True if the complete `scores.get` answer stays within Orca's limit. */
export function fitsScores(scores: ScoresState): boolean {
  return answerBytes(scores) <= ANSWER_BYTES
}
