// Reads the object of `modelier status --json`. It refuses a wrong type, also in a field that the
// plugin does not show, and copies only the fields that the plugin shows.
import type { Cell, Pool, Problem, Rejected, Route, Status, Window } from './protocol.ts'

export class UnknownSchema extends Error {}

type Json = Record<string, unknown>

const GRADES = new Set(['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN'])
const TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/

function object(value: unknown): Json {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('object')
  return value as Json
}

function list(value: unknown): unknown[] {
  if (!Array.isArray(value)) throw new Error('list')
  return value
}

function text(value: unknown): string {
  if (typeof value !== 'string') throw new Error('text')
  return value
}

function flag(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new Error('flag')
  return value
}

function number(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error('number')
  return value
}

function grade(value: unknown): string {
  if (!GRADES.has(text(value))) throw new Error('grade')
  return value as string
}

function time(value: unknown): number {
  const at = TIME.test(text(value)) ? Date.parse(value as string) : NaN
  if (Number.isNaN(at)) throw new Error('time')
  return at
}

/** For the fields that the contract permits to be null. A missing field is not null. */
function orNull<T>(value: unknown, read: (value: unknown) => T): T | null {
  return value === null ? null : read(value)
}

function window(value: unknown): Window {
  const item = object(value)
  return {
    window: text(item.window),
    usedPct: orNull(item.used_pct, number),
    resetsAt: orNull(item.resets_at, time)
  }
}

function pool(value: unknown): Pool {
  const item = object(value)
  orNull(item.pace, text)
  text(item.reason)
  return {
    pool: text(item.pool),
    grade: grade(item.grade),
    expiring: flag(item.expiring),
    unmetered: flag(item.unmetered),
    windows: list(item.windows).map(window)
  }
}

function route(value: unknown): Route {
  const item = object(value)
  text(item.vendor)
  text(item.pool)
  number(item.score)
  flag(item.blind)
  flag(item.overflow)
  return {
    route: text(item.route),
    agent: text(item.agent),
    model: text(item.model),
    effort: orNull(item.effort, text),
    grade: grade(item.grade),
    reason: text(item.reason)
  }
}

function rejected(value: unknown): Rejected {
  const item = object(value)
  return {
    route: text(item.route),
    agent: text(item.agent),
    model: text(item.model),
    reason: text(item.reason)
  }
}

function cell(value: unknown): Cell {
  const item = object(value)
  return {
    tier: text(item.tier),
    domain: text(item.domain),
    warnings: list(item.warnings).map(text),
    primary: orNull(item.primary, route),
    alternatives: list(item.alternatives).map(route),
    rejected: list(item.rejected).map(rejected)
  }
}

/** A usage problem names a pool, or a source such as `command 1`. */
function problem(value: unknown): Problem {
  const item = object(value)
  return { name: text(item.pool ?? item.source), reason: text(item.reason) }
}

/** Throws `UnknownSchema` for another schema, and `Error` for data that is not in the contract. */
export function parseStatus(output: string): Status {
  const data = object(JSON.parse(output))
  if (data.schema !== 1) throw new UnknownSchema()
  time(data.time)
  return {
    pools: list(data.pools).map(pool),
    cells: list(data.cells).map(cell),
    problems: list(data.usage_problems).map(problem)
  }
}
