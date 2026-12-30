// Reads the object of `modelier status --json`. It copies only the fields that the plugin shows.
import type { Cell, Pool, Problem, Rejected, Route, Status, Window } from './protocol.ts'

export class UnknownSchema extends Error {}

type Json = Record<string, unknown>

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

function time(value: unknown): number | null {
  const at = typeof value === 'string' ? Date.parse(value) : NaN
  return Number.isNaN(at) ? null : at
}

function window(value: unknown): Window {
  const item = object(value)
  return {
    window: text(item.window),
    usedPct: typeof item.used_pct === 'number' ? item.used_pct : null,
    resetsAt: time(item.resets_at)
  }
}

function pool(value: unknown): Pool {
  const item = object(value)
  return {
    pool: text(item.pool),
    grade: text(item.grade),
    unmetered: item.unmetered === true,
    windows: list(item.windows).map(window)
  }
}

function route(value: unknown): Route {
  const item = object(value)
  return {
    route: text(item.route),
    agent: text(item.agent),
    model: text(item.model),
    effort: typeof item.effort === 'string' ? item.effort : null,
    grade: text(item.grade),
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
    primary: item.primary === null ? null : route(item.primary),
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
  return {
    pools: list(data.pools).map(pool),
    cells: list(data.cells).map(cell),
    problems: list(data.usage_problems).map(problem)
  }
}
