// Reads the objects of `modelier status --json`, `modelier leader --json` and
// `modelier choices --json`. It refuses a wrong type, also in a field that the plugin does not
// show, and copies only the fields that the plugin shows.
import {
  isPriority,
  type AvoidChoice,
  type Cell,
  type Choices,
  type Leader,
  type LimitChoice,
  type ModelScore,
  type NoteChoice,
  type PinChoice,
  type Pool,
  type Priority,
  type Problem,
  type Rules,
  type ScoreSource,
  type ScoreValue,
  type Scores
} from './protocol.ts'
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
  text: 256,
  /** Notes and choice comments in `choices.json`, counted in value characters. */
  note: 500,
  scoreSources: 20,
  scoreModels: 500,
  scoreRows: 200
}

type Json = Record<string, unknown>

const GRADES = new Set(['GREEN', 'AMBER', 'RED', 'DEGRADED', 'UNKNOWN'])
const SCORE_STATUSES = new Set(['rated', 'ambiguous', 'unrated'])
const CHOICE_LISTS = new Set(['pins', 'avoid', 'limits', 'notes'])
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

function text(value: unknown, max = LIMITS.text): string {
  if (typeof value !== 'string') throw new Error('text')
  if (JSON.stringify(value).length - 2 > max) throw new TooMuch()
  return value
}

function codePoints(value: string): number {
  let count = 0
  for (const _ of value) count += 1
  return count
}

/** Counts Unicode code points (matching Python `len()`), not UTF-16 units or JSON escapes. */
function choiceText(value: unknown, max = LIMITS.note): string {
  if (typeof value !== 'string') throw new Error('text')
  if (codePoints(value) > max) throw new TooMuch()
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

function optional<T>(value: unknown, read: (value: unknown) => T): T | undefined {
  return value === undefined ? undefined : read(value)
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
  const result: Pool = {
    pool: text(item.pool),
    plan: orNull(item.plan ?? null, text),
    grade: grade(item.grade),
    expiring: flag(item.expiring),
    unmetered: flag(item.unmetered),
    windows: list(item.windows, LIMITS.windows).map(window)
  }
  if (item.source !== undefined) result.source = orNull(item.source, text)
  return result
}

function quietHours(value: unknown): [number, number] {
  const pair = list(value, 2)
  if (pair.length !== 2) throw new Error('quiet_hours')
  return [number(pair[0]), number(pair[1])]
}

function hookMode(value: unknown): 'warn' | 'block' {
  const mode = text(value)
  if (mode !== 'warn' && mode !== 'block') throw new Error('mode')
  return mode
}

function rules(value: unknown): Rules {
  const item = object(value)
  const parsed: Rules = {}
  if (item.amber !== undefined) parsed.amber = number(item.amber)
  if (item.red !== undefined) parsed.red = number(item.red)
  if (item.daily_pct !== undefined) parsed.dailyPct = number(item.daily_pct)
  if (item.expiring_hours !== undefined) parsed.expiringHours = number(item.expiring_hours)
  if (item.expiring_max_pct !== undefined) parsed.expiringMaxPct = number(item.expiring_max_pct)
  if (item.quiet_hours !== undefined) parsed.quietHours = orNull(item.quiet_hours, quietHours)
  if (item.timezone !== undefined) parsed.timezone = text(item.timezone)
  if (item.mode !== undefined) parsed.mode = orNull(item.mode, hookMode)
  return parsed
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
    warnings: list(item.warnings, LIMITS.warnings).map((each) => text(each)),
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
  const result: Status = {
    pools,
    cells: list(data.cells, LIMITS.cells).map(cell),
    problems: list(data.usage_problems, LIMITS.problems).map(problem)
  }
  if (data.rules !== undefined) result.rules = rules(data.rules)
  return result
}

function scope(item: Json): { tiers?: string[]; domains?: string[] } {
  const result: { tiers?: string[]; domains?: string[] } = {}
  if (item.tiers !== undefined) {
    result.tiers = list(item.tiers, LIMITS.cells).map((v) => choiceText(v, LIMITS.text))
  }
  if (item.domains !== undefined) {
    result.domains = list(item.domains, LIMITS.cells).map((v) => choiceText(v, LIMITS.text))
  }
  return result
}

function choiceMeta(item: Json): { note?: string | null; date?: string } {
  const result: { note?: string | null; date?: string } = {}
  if (item.note !== undefined) result.note = orNull(item.note, (v) => choiceText(v, LIMITS.note))
  if (item.date !== undefined) result.date = choiceText(item.date, LIMITS.text)
  return result
}

function pinChoice(value: unknown): PinChoice {
  const item = object(value)
  const result: PinChoice = {
    id: choiceText(item.id, LIMITS.text),
    route: choiceText(item.route, LIMITS.text),
    ...scope(item),
    ...choiceMeta(item)
  }
  if (item.effort !== undefined) result.effort = orNull(item.effort, (v) => choiceText(v, LIMITS.text))
  return result
}

function avoidChoice(value: unknown): AvoidChoice {
  const item = object(value)
  const targets = (['route', 'vendor', 'pool'] as const).filter((key) => item[key] !== undefined)
  if (targets.length !== 1) throw new Error('avoid')
  const target = targets[0]
  return {
    id: choiceText(item.id, LIMITS.text),
    target,
    name: choiceText(item[target], LIMITS.text),
    ...scope(item),
    ...choiceMeta(item)
  }
}

function limitChoice(value: unknown): LimitChoice {
  const item = object(value)
  const stopAt = number(item.stop_at)
  if (stopAt < 0 || stopAt > 100) throw new Error('stop_at')
  return {
    id: choiceText(item.id, LIMITS.text),
    pool: choiceText(item.pool, LIMITS.text),
    window: choiceText(item.window, LIMITS.text),
    stopAt,
    ...choiceMeta(item)
  }
}

function noteChoice(value: unknown): NoteChoice {
  const item = object(value)
  const result: NoteChoice = {
    id: choiceText(item.id, LIMITS.text),
    text: choiceText(item.text, LIMITS.note)
  }
  if (item.date !== undefined) result.date = choiceText(item.date, LIMITS.text)
  return result
}

/** Parses `modelier choices --json`. Requires `action: "show"`. */
export function parseChoices(json: string): Choices {
  const data = output(json)
  if (data.action !== 'show') throw new Error('action')
  let priority: Priority = 'balance'
  if (data.priority !== undefined) {
    if (!isPriority(data.priority)) throw new Error('priority')
    priority = data.priority
  }
  return {
    priority,
    pins: optional(data.pins, (v) => list(v, LIMITS.routes).map(pinChoice)) ?? [],
    avoid: optional(data.avoid, (v) => list(v, LIMITS.routes).map(avoidChoice)) ?? [],
    limits: optional(data.limits, (v) => list(v, LIMITS.routes).map(limitChoice)) ?? [],
    notes: optional(data.notes, (v) => list(v, LIMITS.routes).map(noteChoice)) ?? []
  }
}

/** Parses `modelier choices priority VALUE --json` and verifies the exact requested priority. */
export function parsePriorityResult(json: string, expected: Priority): Priority {
  const data = output(json)
  if (data.action !== 'priority') throw new Error('action')
  if (data.priority !== expected) throw new Error('priority')
  return expected
}

export type ChoiceResult = { action: string; warnings: string[] }

const VALID_ACTIONS: Record<'pins' | 'avoid' | 'limits' | 'remove', readonly string[]> = {
  pins: ['added', 'replaced', 'unchanged'],
  avoid: ['added', 'unchanged'],
  limits: ['added', 'replaced', 'unchanged'],
  remove: ['removed']
}

/** Parses the JSON answer of `modelier choices pin|avoid|limit|remove --json`. */
export function parseChoiceResult(
  json: string,
  expected: 'pins' | 'avoid' | 'limits' | 'remove'
): ChoiceResult {
  const data = output(json)
  const action = choiceText(data.action, LIMITS.text)
  if (!VALID_ACTIONS[expected].includes(action)) throw new Error('action')
  const listName = choiceText(data.list, LIMITS.text)
  if (expected === 'remove') {
    if (!CHOICE_LISTS.has(listName)) throw new Error('list')
  } else if (listName !== expected) {
    throw new Error('list')
  }
  const warnings =
    optional(data.warnings, (v) => list(v, LIMITS.warnings).map((w) => choiceText(w, LIMITS.note))) ??
    []
  return { action, warnings }
}

function httpsUrl(value: unknown): string {
  const raw = text(value)
  let parsed: URL
  try {
    parsed = new URL(raw)
  } catch {
    throw new Error('url')
  }
  if (parsed.protocol !== 'https:') throw new Error('url')
  return raw
}

function scoreStatus(value: unknown): string {
  const valueText = text(value)
  if (!SCORE_STATUSES.has(valueText)) throw new Error('score_status')
  return valueText
}

type RawScoreRow = {
  source: string
  metric: string
  category: string
  effort: string | null
  value: number
  rank: number
}

function scoreRow(value: unknown): RawScoreRow {
  const item = object(value)
  const rank = number(item.rank)
  if (!Number.isInteger(rank) || rank < 1) throw new Error('rank')
  return {
    source: text(item.source),
    metric: text(item.metric),
    category: text(item.category),
    effort: orNull(item.effort, text),
    value: number(item.value),
    rank
  }
}

function betterByValue(a: ScoreValue, b: ScoreValue): boolean {
  return a.value !== b.value ? a.value > b.value : a.rank < b.rank
}

function betterByRank(a: ScoreValue, b: ScoreValue): boolean {
  return a.rank !== b.rank ? a.rank < b.rank : a.value > b.value
}

function reduceArena(rows: RawScoreRow[]): {
  effort: string | null
  code: ScoreValue | null
  work: ScoreValue | null
} {
  const byEffort = new Map<string, { effort: string | null; code?: ScoreValue; work?: ScoreValue }>()
  for (const row of rows) {
    if (row.source !== 'arena' || row.metric !== 'capability') continue
    const key = row.effort ?? ''
    const group = byEffort.get(key) ?? { effort: row.effort }
    const candidate: ScoreValue = { value: row.value, rank: row.rank }
    if (row.category === 'code') {
      if (!group.code || betterByValue(candidate, group.code)) group.code = candidate
    } else if (row.category === 'work') {
      if (!group.work || betterByValue(candidate, group.work)) group.work = candidate
    }
    byEffort.set(key, group)
  }
  let chosen: { effort: string | null; code: ScoreValue; work?: ScoreValue } | undefined
  for (const group of byEffort.values()) {
    if (!group.code) continue
    if (!chosen || betterByValue(group.code, chosen.code)) {
      chosen = { effort: group.effort, code: group.code, work: group.work }
    }
  }
  if (!chosen) return { effort: null, code: null, work: null }
  return { effort: chosen.effort, code: chosen.code, work: chosen.work ?? null }
}

function reduceBest(rows: RawScoreRow[], source: string, metric: string): ScoreValue | null {
  let chosen: ScoreValue | null = null
  for (const row of rows) {
    if (row.source !== source || row.metric !== metric) continue
    const candidate: ScoreValue = { value: row.value, rank: row.rank }
    if (!chosen || betterByRank(candidate, chosen)) chosen = candidate
  }
  return chosen
}

function parseScoreSource(key: string, value: unknown): ScoreSource {
  const item = object(value)
  return {
    key: text(key),
    credit: text(item.credit),
    url: httpsUrl(item.url),
    license: text(item.license),
    fetchedAt: time(item.fetched_at)
  }
}

function parseModelScore(value: unknown): ModelScore {
  const item = object(value)
  const agent = text(item.agent)
  const model = text(item.model)
  scoreStatus(item.status)
  const matches = object(item.matches)
  const matchRated = new Map<string, boolean>()
  for (const [key, rawMatch] of Object.entries(matches)) {
    const match = object(rawMatch)
    const status = scoreStatus(match.status)
    list(match.candidates, LIMITS.scoreRows).forEach((candidate) => text(candidate))
    matchRated.set(key, status === 'rated')
  }
  const rows = list(item.scores, LIMITS.scoreRows).map(scoreRow)
  const arena = matchRated.get('arena')
    ? reduceArena(rows)
    : { effort: null, code: null, work: null }
  const epochIndex = matchRated.get('epoch')
    ? reduceBest(rows, 'epoch', 'capabilities_index')
    : null
  const aaCodingAgent = matchRated.get('openrouter')
    ? reduceBest(rows, 'openrouter', 'coding_agent_index')
    : null
  return {
    agent,
    model,
    arenaEffort: arena.effort,
    arenaCode: arena.code,
    arenaWork: arena.work,
    epochIndex,
    aaCodingAgent
  }
}

/** Parses `modelier score --json` and reduces it to the fields shown by the Rules tab. */
export function parseScores(json: string): Scores {
  const data = output(json)
  if (data.kind !== 'scores') throw new Error('kind')
  time(data.scored_at)
  flag(data.versions_checked)
  const sourceEntries = Object.entries(object(data.sources))
  if (sourceEntries.length === 0) throw new Error('sources')
  if (sourceEntries.length > LIMITS.scoreSources) throw new TooMuch()
  const sources = sourceEntries.map(([key, meta]) => parseScoreSource(key, meta))
  const seen = new Set<string>()
  const models: ModelScore[] = []
  for (const rawEntry of list(data.models, LIMITS.scoreModels)) {
    const parsed = parseModelScore(rawEntry)
    if (seen.has(parsed.model)) continue
    seen.add(parsed.model)
    models.push(parsed)
  }
  return { sources, models }
}
