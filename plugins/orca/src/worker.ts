// Reads the status, choices and leaders on a timer and on request. It keeps the result in memory
// only. The status shows as soon as it is there. The leaders follow when their command ends.
import type { OrcaWorkerApi } from 'orca/worker'
import { BAR_ITEM, barItem } from './bar.ts'
import {
  isPriority,
  listedRoutes,
  sameJson,
  samePinTiers,
  TIERS,
  type Choices,
  type Leader,
  type State,
  type Status
} from './protocol.ts'
import {
  avoidChoice,
  limitChoice,
  pinChoice,
  readChoices,
  readLeaders,
  readStatus,
  removeChoice,
  setPriority,
  TOO_MUCH,
  type ReadResult
} from './read.ts'
import { fits } from './size.ts'

const DEFAULT_MINUTES = 10
const MIN_MINUTES = 5
const MAX_MINUTES = 1440

let stop = (): void => {}

function invalidParams(message: string): Error {
  return Object.assign(new Error(message), { code: 'invalid_params' })
}

function asObject(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw invalidParams('Expected an object.')
  }
  return value as Record<string, unknown>
}

function knownRoutes(data: Status | null): Set<string> {
  return new Set(listedRoutes(data).map((item) => item.route))
}

function knownTiers(data: Status | null): Set<string> {
  const valid = new Set<string>(TIERS)
  const tiers = new Set<string>()
  if (!data) return tiers
  for (const cell of data.cells) {
    if (valid.has(cell.tier)) tiers.add(cell.tier)
  }
  return tiers
}

function validTier(value: unknown, data: Status | null): string | null {
  if (value === undefined || value === null) return null
  if (typeof value !== 'string' || !knownTiers(data).has(value)) {
    throw invalidParams('Invalid tier.')
  }
  return value
}

function validRouteAndTier(
  input: unknown,
  data: Status | null
): { route: string; tier: string | null } {
  const obj = asObject(input)
  if (typeof obj.route !== 'string' || !knownRoutes(data).has(obj.route)) {
    throw invalidParams('Invalid route.')
  }
  return { route: obj.route, tier: validTier(obj.tier, data) }
}

export default function activate(orca: OrcaWorkerApi): void {
  const state: State = {
    data: null,
    leaders: null,
    priority: null,
    choices: null,
    choicesError: null,
    choiceWarnings: [],
    readAt: null,
    error: null,
    loading: false
  }
  const abort = new AbortController()
  /** One for each leader command that runs. */
  const leaderRuns = new Set<AbortController>()
  /** Stops the leader command of the data that shows. */
  let shownRun: AbortController | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let running = false
  let again = false
  let changing = false

  async function setting(key: string): Promise<unknown> {
    try {
      return await orca.settings.get(key)
    } catch {
      return undefined
    }
  }

  async function command(): Promise<string> {
    const value = await setting('command')
    return typeof value === 'string' && value.trim() ? value.trim() : 'modelier'
  }

  async function minutes(): Promise<number> {
    const value = await setting('refreshMinutes')
    if (typeof value !== 'number' || !Number.isFinite(value)) return DEFAULT_MINUTES
    return Math.min(MAX_MINUTES, Math.max(MIN_MINUTES, value))
  }

  async function showBar(): Promise<void> {
    try {
      await orca.host.call('statusBar.update', { id: BAR_ITEM, ...barItem(state) })
    } catch {
      orca.log('The status bar item was not updated.')
    }
  }

  async function schedule(): Promise<void> {
    const wait = await minutes()
    clearTimeout(timer)
    if (!abort.signal.aborted) timer = setTimeout(() => void read(), wait * 60_000)
  }

  const changed = () => orca.panels.post('status.changed', {})

  function applyChoices(result: ReadResult<Choices>): void {
    if (!('data' in result)) {
      state.choicesError = result.error
      return
    }
    const { priority, ...lists } = result.data
    if (fits(state.data, state.leaders, lists, state.choiceWarnings)) {
      state.priority = priority
      state.choices = lists
      state.choicesError = null
    } else {
      state.choicesError = TOO_MUCH.error
      orca.log('The choices do not show, because the panel cannot take that much data.')
    }
  }

  /** Adds the leaders of one read, if the data of that read still shows. */
  async function addLeaders(data: Status, leaders: Promise<ReadResult<Leader[]>>): Promise<void> {
    const result = await leaders
    // A failed leader read is not an error: an older modelier or policy has no leaders.
    if (abort.signal.aborted || state.data !== data || !('data' in result)) return
    if (!fits(data, result.data, state.choices, state.choiceWarnings)) {
      orca.log('The leaders do not show, because the panel cannot take that much data.')
      return
    }
    state.leaders = result.data
    changed()
  }

  /** One status read at a time. A leader command can still run after it. */
  async function read(): Promise<void> {
    if (running || abort.signal.aborted) return
    running = true
    state.loading = true
    clearTimeout(timer)
    do {
      again = false
      const path = await command()
      if (abort.signal.aborted) return
      const run = new AbortController()
      leaderRuns.add(run)
      const leaders = readLeaders(path, { signal: run.signal }).finally(() =>
        leaderRuns.delete(run)
      )
      const [answer, choice] = await Promise.all([
        readStatus(path, { signal: abort.signal }),
        readChoices(path, { signal: abort.signal })
      ])
      if (abort.signal.aborted) return
      if (again) continue
      const result = 'data' in answer && !fits(answer.data) ? TOO_MUCH : answer
      if ('data' in result) {
        shownRun?.abort()
        shownRun = run
        state.data = result.data
        // The old leaders do not go with the new data.
        state.leaders = null
        state.readAt = Date.now()
        state.error = null
        applyChoices(choice)
        void addLeaders(result.data, leaders)
      } else {
        run.abort()
        state.error = result.error
        applyChoices(choice)
      }
    } while (again)
    running = false
    state.loading = false
    changed()
    await showBar()
    await schedule()
  }

  async function mutateChoice<T>(
    run: (path: string) => Promise<ReadResult<T>>,
    onSuccess: (value: T) => void
  ): Promise<{ state: State; ok: boolean }> {
    if (changing) throw Object.assign(new Error('A choice change is running.'), { code: 'conflict' })
    changing = true
    state.choiceWarnings = []
    try {
      const path = await command()
      if (abort.signal.aborted) return { state: { ...state }, ok: false }
      const result = await run(path)
      if (!('data' in result)) {
        const refreshed = await readChoices(path, { signal: abort.signal })
        if (!abort.signal.aborted) {
          applyChoices(refreshed)
          changed()
        }
        return { state: { ...state }, ok: false }
      }
      onSuccess(result.data)
      if (running) again = true
      else void read()
      return { state: { ...state }, ok: true }
    } finally {
      changing = false
    }
  }

  orca.panels.handle('status.get', () => ({ ...state }))
  orca.panels.handle('status.read', () => {
    void read()
    return { ...state }
  })
  orca.panels.handle('priority.set', (input) => {
    const value = asObject(input).priority
    if (!isPriority(value)) throw invalidParams('Invalid priority.')
    return mutateChoice(
      (path) => setPriority(path, value, { signal: abort.signal }),
      (priority) => {
        state.priority = priority
      }
    )
  })
  orca.panels.handle('choices.pin', (input) => {
    const { route, tier } = validRouteAndTier(input, state.data)
    const duplicate = (state.choices?.pins ?? []).some(
      (pin) =>
        pin.route === route &&
        (!pin.domains || pin.domains.length === 0) &&
        samePinTiers(pin.tiers, tier)
    )
    if (duplicate) throw invalidParams('A pin for this model and scope already exists.')
    return mutateChoice(
      (path) => pinChoice(path, route, tier, { signal: abort.signal }),
      ({ warnings }) => {
        state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.avoid', (input) => {
    const { route, tier } = validRouteAndTier(input, state.data)
    return mutateChoice(
      (path) => avoidChoice(path, route, tier, { signal: abort.signal }),
      ({ warnings }) => {
        state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.limit', (input) => {
    const obj = asObject(input)
    const pool =
      typeof obj.pool === 'string'
        ? state.data?.pools.find((each) => each.pool === obj.pool && !each.unmetered)
        : undefined
    if (!pool) throw invalidParams('Invalid pool.')
    if (
      typeof obj.window !== 'string' ||
      obj.window === 'balance' ||
      !pool.windows.some((each) => each.window === obj.window)
    ) {
      throw invalidParams('Invalid window.')
    }
    const stopAt = obj.stopAt
    if (typeof stopAt !== 'number' || !Number.isFinite(stopAt) || stopAt < 1 || stopAt > 100) {
      throw invalidParams('Invalid limit percentage.')
    }
    const window = obj.window
    const existing = (state.choices?.limits ?? []).filter(
      (item) => item.pool === pool.pool && item.window === window
    )
    if (existing.length > 1) {
      throw invalidParams('Multiple limits exist for this pool and window.')
    }
    const note = existing[0]?.note ?? null
    return mutateChoice(
      (path) => limitChoice(path, pool.pool, window, stopAt, note, { signal: abort.signal }),
      ({ warnings }) => {
        state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.remove', (input) => {
    const item = asObject(asObject(input).item)
    const list = state.choices
    const found =
      list !== null && list !== undefined
        ? [...list.pins, ...list.avoid, ...list.limits, ...list.notes].find((each) =>
            sameJson(each, item)
          )
        : undefined
    if (!found) throw invalidParams('Choice item changed or not found.')
    return mutateChoice(
      (path) => removeChoice(path, found.id, { signal: abort.signal }),
      ({ warnings }) => {
        state.choiceWarnings = warnings
      }
    )
  })
  orca.commands.register('read', () => {
    void read()
  })
  orca.settings.onDidChange(({ key }) => {
    // A read that runs now can have the old command, so it reads one more time.
    if (key === 'command' && running) again = true
    else if (key === 'command') void read()
    else if (!running) void schedule()
  })

  stop = () => {
    abort.abort()
    for (const run of leaderRuns) run.abort()
    clearTimeout(timer)
  }
  void read()
}

export function deactivate(): void {
  stop()
}
