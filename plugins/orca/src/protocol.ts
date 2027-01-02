// The panel <-> worker contract, and the parts of the `modelier` output that both read.

export const PRIORITIES = ['performance', 'balance', 'saving'] as const
export type Priority = (typeof PRIORITIES)[number]
export const isPriority = (value: unknown): value is Priority =>
  typeof value === 'string' && (PRIORITIES as readonly string[]).includes(value)

export const TIERS = ['frontier', 'standard', 'fast', 'trivial'] as const
export const DOMAINS = [
  'coding',
  'agentic',
  'reasoning',
  'planning',
  'review',
  'writing',
  'knowledge',
  'korean',
  'visual',
  'classification',
  'general'
] as const
export const MAX_MODEL_OPTIONS = 500

export type Route = {
  route: string
  pool: string
  agent: string
  model: string
  effort: string | null
  grade: string
  reason: string
}

export type Rejected = { route: string; agent: string; model: string; reason: string }

export type Cell = {
  tier: string
  domain: string
  warnings: string[]
  primary: Route | null
  alternatives: Route[]
  rejected: Rejected[]
}

export type Window = { window: string; usedPct: number | null; resetsAt: number | null }

export type Pool = {
  plan?: string | null
  source?: string | null
  pool: string
  grade: string
  /** The quota ends soon, so the grade can be GREEN with a high use. */
  expiring: boolean
  unmetered: boolean
  windows: Window[]
}

export type Rules = {
  amber?: number
  red?: number
  dailyPct?: number
  expiringHours?: number
  expiringMaxPct?: number
  quietHours?: [number, number] | null
  timezone?: string
  mode?: 'warn' | 'block' | null
}

export type Problem = { name: string; reason: string }

export type Status = { pools: Pool[]; cells: Cell[]; problems: Problem[]; rules?: Rules }

/** A route that can lead. It does not say who leads now. */
export type Leader = {
  route: string
  pool: string
  agent: string
  model: string
  effort: string | null
  grade: string
}

export type PinChoice = {
  id: string
  route: string
  tiers?: string[]
  domains?: string[]
  effort?: string | null
  note?: string | null
  date?: string
}

export type AvoidChoice = {
  id: string
  target: 'route' | 'vendor' | 'pool'
  name: string
  tiers?: string[]
  domains?: string[]
  note?: string | null
  date?: string
}

export type LimitChoice = {
  id: string
  pool: string
  window: string
  stopAt: number
  note?: string | null
  date?: string
}

export type NoteChoice = {
  id: string
  text: string
  date?: string
}

export type ChoiceItem = PinChoice | AvoidChoice | LimitChoice | NoteChoice

export type ChoiceLists = {
  pins: PinChoice[]
  avoid: AvoidChoice[]
  limits: LimitChoice[]
  notes: NoteChoice[]
}

export type Choices = ChoiceLists & { priority: Priority }

export type ListedRoute = { route: string; model: string; agent: string }

/** First `MAX_MODEL_OPTIONS` unique routes in policy order, matching Orca's Select limit. */
export function listedRoutes(data: Status | null): ListedRoute[] {
  if (!data) return []
  const seen = new Set<string>()
  const result: ListedRoute[] = []
  for (const cell of data.cells) {
    const candidates = [
      ...(cell.primary ? [cell.primary] : []),
      ...cell.alternatives,
      ...cell.rejected
    ]
    for (const item of candidates) {
      if (seen.has(item.route)) continue
      seen.add(item.route)
      result.push({ route: item.route, model: item.model, agent: item.agent })
      if (result.length >= MAX_MODEL_OPTIONS) return result
    }
  }
  return result
}

/** Order-independent structural equality for JSON values (e.g. choice items). */
export function sameJson(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true
  if (typeof a !== typeof b || a === null || b === null) return false
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false
    return a.every((item, index) => sameJson(item, b[index]))
  }
  if (typeof a === 'object' && typeof b === 'object') {
    const objA = a as Record<string, unknown>
    const objB = b as Record<string, unknown>
    const keysA = Object.keys(objA).filter((k) => objA[k] !== undefined)
    const keysB = Object.keys(objB).filter((k) => objB[k] !== undefined)
    if (keysA.length !== keysB.length) return false
    return keysA.every((key) => Object.hasOwn(objB, key) && sameJson(objA[key], objB[key]))
  }
  return false
}

function coversAll(values: readonly string[] | undefined, universe: readonly string[]): boolean {
  if (!values || values.length === 0) return true
  const set = new Set(values)
  return universe.every((item) => set.has(item))
}

/** True when `values` omits its list or covers every item in `universe`. */
export const isAllScope = coversAll

/** Matches a pin against a route and a tier (`null` means all tiers). */
export function samePinScope(pin: PinChoice, route: string, tier: string | null): boolean {
  if (pin.route !== route) return false
  if (!coversAll(pin.domains, DOMAINS)) return false
  if (tier === null) return coversAll(pin.tiers, TIERS)
  return pin.tiers?.length === 1 && pin.tiers[0] === tier
}

/** `kind` selects the advice in the panel. `message` is fixed text: it never copies output. */
export type ReadError = {
  kind: 'not_found' | 'not_runnable' | 'timeout' | 'failed' | 'bad_data'
  message: string
  /** The number in `message`: an exit code, or the seconds of a timeout. */
  value?: number
  /** Why `bad_data` is bad, or why a failure happened, if the cause is known. */
  cause?: 'too_much' | 'unknown_schema' | 'needs_models'
}

export type ScoreValue = {
  value: number
  rank: number
}

export type ModelScore = {
  agent: string
  model: string
  arenaEffort: string | null
  arenaCode: ScoreValue | null
  arenaWork: ScoreValue | null
  epochIndex: ScoreValue | null
  aaCodingAgent: ScoreValue | null
}

export type ScoreSource = {
  key: string
  credit: string
  url: string
  license: string
  fetchedAt: number
}

export type Scores = {
  sources: ScoreSource[]
  models: ModelScore[]
}

export type ScoresState = {
  data: Scores | null
  readAt: number | null
  error: ReadError | null
  loading: boolean
}

export type State = {
  /** The last good data, kept when a later read fails. */
  data: Status | null
  /**
   * The next leader and its alternatives, from the read of `data`. Null while the leader command
   * runs, after it failed, or if the answer to the panel would be too large with them.
   */
  leaders: Leader[] | null
  /** Present priority from `modelier choices --json`, or null if no read succeeded yet. */
  priority: Priority | null
  /** Present choices from `modelier choices --json`, or null if no read succeeded yet. */
  choices?: ChoiceLists | null
  /** Error from the last `modelier choices --json` read, if it failed. */
  choicesError?: ReadError | null
  /** Warnings returned by the last choice change command. */
  choiceWarnings?: string[]
  /** When `data` was read, in milliseconds. */
  readAt: number | null
  error: ReadError | null
  loading: boolean
}

declare module 'orca' {
  interface PluginRequests {
    /** The state now. It does not wait for a read. */
    'status.get': { output: State }
    /** Starts a read, if none runs, and answers the state now. */
    'status.read': { output: State }
    /** Changes the priority and starts a status read when it succeeds. */
    'priority.set': { input: { priority: Priority }; output: { state: State; ok: boolean } }
    /** Pins a route for one tier or all tiers, then re-reads choices and status. */
    'choices.pin': {
      input: { route: string; tier?: string | null }
      output: { state: State; ok: boolean }
    }
    /** Avoids a route for one tier or all tiers, then re-reads choices and status. */
    'choices.avoid': {
      input: { route: string; tier?: string | null }
      output: { state: State; ok: boolean }
    }
    /** Limits a pool window to a stop-at percentage, then re-reads choices and status. */
    'choices.limit': {
      input: { pool: string; window: string; stopAt: number }
      output: { state: State; ok: boolean }
    }
    /** Removes one choice item matching the full object, then re-reads choices and status. */
    'choices.remove': { input: { item: ChoiceItem }; output: { state: State; ok: boolean } }
    /** The score state in memory now. It does not start a read. */
    'scores.get': { output: ScoresState }
    /** Returns cached scores if under 1 hour old, or starts a read when needed. */
    'scores.read': { input?: { force?: boolean }; output: ScoresState }
  }
  interface PluginPanelEvents {
    /** A read ended. The panel then asks for the state, which can be larger than a post. */
    'status.changed': Record<string, never>
    /** A score read ended. The panel then asks for the score state. */
    'scores.changed': Record<string, never>
  }
}
