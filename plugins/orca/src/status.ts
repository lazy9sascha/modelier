// Reads the objects of `modelier status --json` and `modelier leader --json`. It refuses a wrong
// type, also in a field that the plugin does not show, and copies only the fields that the plugin
// shows.
import { isPriority, type Cell, type Leader, type Pool, type Priority, type Problem } from './protocol.ts'
import type { Rejected, Route, Status, Window } from './protocol.ts'

export class UnknownSchema extends Error {}
export class TooMuch extends Error {}

/** With these, the panel can draw all data that the reader takes. See `panel.test.tsx`. */
export const LIMITS = {
  pools: 100,
  /** In all pools together. */
  windows: 100,
  /** 4 tiers and 12 domains. */
  cells: 48,
  /** In each list of a cell or of the leader object. */
  routes: 50,
  /** In each cell. */
  warnings: 20,
  problems: 100,
  /** Characters as JSON writes them, so a quote or a backslash counts as two. */
  text: 256
}

type Json = Record<string, unknown>

const GRADES = new Set(['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN'])
const TIME =
  /^(\d{4})-(\d{2})-(\d{2})T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?(Z|[+-]([01]\d|2[0-3]):[0-5]\d)$/

function object(value: unknown): Json {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error('object')
  return value as Json
}

function list(value: unknown, max: number): unknown[] {
  if (!Array.isArray(value)) throw new Error('list')
  if (value.length > max) throw new TooMuch()
  return value
}

function text(value: unknown): string {
  if (typeof value !== 'string') throw new Error('text')
  if (JSON.stringify(value).length - 2 > LIMITS.text) throw new TooMuch()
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

/** `Date.parse` moves a date such as 30 February into the next month, so the day is checked. */
function time(value: unknown): number {
  const [, year, month, day] = TIME.exec(text(value)) ?? []
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)))
  const real = date.getUTCMonth() === Number(month) - 1 && date.getUTCDate() === Number(day)
  const at = real ? Date.parse(value as string) : NaN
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
    plan: orNull(item.plan ?? null, text),
    grade: grade(item.grade),
    expiring: flag(item.expiring),
    unmetered: flag(item.unmetered),
    windows: list(item.windows, LIMITS.windows).map(window)
  }
}

function route(value: unknown): Route {
  const item = object(value)
  text(item.vendor)
  number(item.score)
  flag(item.blind)
  flag(item.overflow)
  return {
    route: text(item.route),
    pool: text(item.pool),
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
    warnings: list(item.warnings, LIMITS.warnings).map(text),
    primary: orNull(item.primary, route),
    alternatives: list(item.alternatives, LIMITS.routes).map(route),
    rejected: list(item.rejected, LIMITS.routes).map(rejected)
  }
}

/** A usage problem names a pool, or a source such as `command 1`. */
function problem(value: unknown): Problem {
  const item = object(value)
  return { name: text(item.pool ?? item.source), reason: text(item.reason) }
}

function leader(value: unknown): Leader {
  const item = object(value)
  text(item.vendor)
  flag(item.emergency)
  text(item.reason)
  return {
    route: text(item.route),
    pool: text(item.pool),
    agent: text(item.agent),
    model: text(item.model),
    effort: orNull(item.effort, text),
    grade: grade(item.grade)
  }
}

function output(json: string): Json {
  const data = object(JSON.parse(json))
  if (data.schema !== 1) throw new UnknownSchema()
  return data
}

/** The next leader, then its alternatives. It throws as `parseStatus` does. */
export function parseLeaders(json: string): Leader[] {
  const data = output(json)
  const current = object(data.current)
  orNull(current.route, text)
  orNull(current.grade, grade)
  orNull(current.action, text)
  orNull(current.reason, text)
  list(data.rejected, LIMITS.routes).map(rejected)
  list(data.usage_problems, LIMITS.problems).map(problem)
  const next = orNull(data.next, leader)
  const others = list(data.alternatives, LIMITS.routes).map(leader)
  return next ? [next, ...others] : []
}

/**
 * Throws `UnknownSchema` for another schema, `TooMuch` above a limit, and `Error` for data that
 * is not in the contract.
 */
export function parseStatus(json: string): Status {
  const data = output(json)
  time(data.time)
  const pools = list(data.pools, LIMITS.pools).map(pool)
  if (pools.reduce((sum, { windows }) => sum + windows.length, 0) > LIMITS.windows) {
    throw new TooMuch()
  }
  return {
    pools,
    cells: list(data.cells, LIMITS.cells).map(cell),
    problems: list(data.usage_problems, LIMITS.problems).map(problem)
  }
}

/** The saved priority, or `balance` when the file has none. */
export function parsePriority(json: string): Priority {
  const data = output(json)
  if (data.priority === undefined) return 'balance'
  if (!isPriority(data.priority)) throw new Error('priority')
  return data.priority
}
