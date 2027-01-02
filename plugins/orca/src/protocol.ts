// The panel <-> worker contract, and the parts of the `modelier` output that both read.

export const PRIORITIES = ['performance', 'balance', 'saving'] as const
export type Priority = (typeof PRIORITIES)[number]
export const isPriority = (value: unknown): value is Priority =>
  typeof value === 'string' && (PRIORITIES as readonly string[]).includes(value)

export const TIERS = ['frontier', 'standard', 'fast', 'trivial'] as const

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

export type ChoiceLists = {
  pins: PinChoice[]
  avoid: AvoidChoice[]
  limits: LimitChoice[]
  notes: NoteChoice[]
}

export type Choices = ChoiceLists & { priority: Priority }

/** `kind` selects the advice in the panel. `message` is fixed text: it never copies output. */
export type ReadError = {
  kind: 'not_found' | 'not_runnable' | 'timeout' | 'failed' | 'bad_data'
  message: string
  /** The number in `message`: an exit code, or the seconds of a timeout. */
  value?: number
  /** Why `bad_data` is bad, if the cause is known. */
  cause?: 'too_much' | 'unknown_schema'
}

export type State = {
  /** The last good data, kept when a later read fails. */
  data: Status | null
  /**
   * The next leader and its alternatives, from the read of `data`. Null while the leader command
   * runs, after it failed, or if the answer to the panel would be too large with them.
   */
  leaders: Leader[] | null
  /** Present priority from `modelier choices --json`, or null if that command failed. */
  priority: Priority | null
  /** Present choices from `modelier choices --json`, or null if that command failed. */
  choices?: ChoiceLists | null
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
    /** Removes one choice item by ID, then re-reads choices and status. */
    'choices.remove': { input: { id: string }; output: { state: State; ok: boolean } }
  }
  interface PluginPanelEvents {
    /** A read ended. The panel then asks for the state, which can be larger than a post. */
    'status.changed': Record<string, never>
  }
}
