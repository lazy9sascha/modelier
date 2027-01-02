// Reads the status, choices and leaders on a timer and on request. It keeps the result in memory
// only. The status shows as soon as it is there. The leaders follow when their command ends.
import type { OrcaWorkerApi } from 'orca/worker'
import { BAR_ITEM, barItem } from './bar.ts'
import {
  isPriority,
  listedRoutes,
  sameJson,
  samePinScope,
  TIERS,
  type Choices,
  type Leader,
  type ScoresState,
  type State,
  type Status
} from './protocol.ts'
import {
  AFTER_CHANGE_TIMEOUT_MS,
  avoidChoice,
  limitChoice,
  pinChoice,
  PREFLIGHT_TIMEOUT_MS,
  readChoices,
  readLeaders,
  readScores,
  readStatus,
  removeChoice,
  setPriority,
  TOO_MUCH,
  type ReadResult
} from './read.ts'
import { fitsScores, fitsState } from './size.ts'

const DEFAULT_MINUTES = 10
const MIN_MINUTES = 5
const MAX_MINUTES = 1440
const SCORE_TTL_MS = 60 * 60 * 1000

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
  let state: State = {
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
  let scoresState: ScoresState = {
    data: null,
    readAt: null,
    error: null,
    loading: false
  }
  const abort = new AbortController()
  /** One for each leader command that runs. */
  const leaderRuns = new Set<AbortController>()
  /** Stops the leader command of the data that shows. */
  let shownRun: AbortController | undefined
  let scoresController: AbortController | undefined
  let scoresRunning = false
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

  /** Merges `choice` into `base` so the full candidate state always fits Orca's limit. */
  function withChoices(base: State, choice: ReadResult<Choices>): State {
    const candidate: State = 'data' in choice
      ? {
          ...base,
          priority: choice.data.priority,
          choices: {
            pins: choice.data.pins,
            avoid: choice.data.avoid,
            limits: choice.data.limits,
            notes: choice.data.notes
          },
          choicesError: null
        }
      : { ...base, choicesError: choice.error }

    if (fitsState(candidate)) return candidate
    orca.log('The choices do not show, because the panel cannot take that much data.')
    const dropped: State = {
      ...candidate,
      choices: null,
      choicesError: TOO_MUCH.error
    }
    return fitsState(dropped) ? dropped : { ...dropped, choiceWarnings: [] }
  }

  /** Adds the leaders of one read, if the data of that read still shows and the full state fits. */
  async function addLeaders(data: Status, leaders: Promise<ReadResult<Leader[]>>): Promise<void> {
    const result = await leaders
    // A failed leader read is not an error: an older modelier or policy has no leaders.
    if (abort.signal.aborted || state.data !== data || !('data' in result)) return
    if (!fitsState({ ...state, leaders: result.data })) {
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
      const dataOnly: State | null =
        'data' in answer
          ? {
              ...state,
              data: answer.data,
              leaders: null,
              readAt: Date.now(),
              error: null,
              loading: false
            }
          : null
      const statusFits =
        dataOnly !== null &&
        fitsState({
          ...dataOnly,
          choices: null,
          choicesError: null,
          choiceWarnings: []
        })
      if (dataOnly && statusFits) {
        shownRun?.abort()
        shownRun = run
        state = { ...withChoices(dataOnly, choice), loading: true }
        void addLeaders(answer.data, leaders)
      } else {
        run.abort()
        const error = 'data' in answer ? TOO_MUCH.error : answer.error
        state = { ...withChoices({ ...state, error }, choice), loading: true }
      }
    } while (again)
    running = false
    state.loading = false
    changed()
    await showBar()
    await schedule()
  }

  function startRefresh(): void {
    if (running) again = true
    else void read()
  }

  /** Reads `modelier score --json` independently of status/leaders/choices, caching for 1 hour. */
  async function readScoresFlow(force: boolean): Promise<void> {
    const fresh =
      scoresState.data !== null &&
      scoresState.readAt !== null &&
      Date.now() - scoresState.readAt < SCORE_TTL_MS
    if ((!force && fresh) || scoresRunning || abort.signal.aborted) return
    scoresRunning = true
    scoresState = { ...scoresState, loading: true, error: null }
    const controller = new AbortController()
    scoresController = controller
    const onAbort = () => controller.abort()
    abort.signal.addEventListener('abort', onAbort, { once: true })
    try {
      const path = await command()
      if (abort.signal.aborted || controller.signal.aborted) return
      const result = await readScores(path, { signal: controller.signal })
      if (abort.signal.aborted || controller.signal.aborted) return
      if ('data' in result) {
        const next: ScoresState = {
          data: result.data,
          readAt: Date.now(),
          error: null,
          loading: false
        }
        if (fitsScores(next)) {
          scoresState = next
        } else {
          orca.log('The scores do not show, because the panel cannot take that much data.')
          scoresState = {
            data: null,
            readAt: null,
            error: TOO_MUCH.error,
            loading: false
          }
        }
      } else {
        scoresState = {
          ...scoresState,
          error: result.error,
          loading: false
        }
      }
    } finally {
      abort.signal.removeEventListener('abort', onAbort)
      if (scoresController === controller) scoresController = undefined
      scoresRunning = false
      if (!abort.signal.aborted) orca.panels.post('scores.changed', {})
    }
  }

  function ensureFreshChoices(): void {
    if (state.choicesError) {
      throw invalidParams('Settings could not be read; refresh before changing.')
    }
  }

  async function mutateChoice<T>(
    run: (path: string) => Promise<ReadResult<T> | null>,
    onSuccess: (value: T) => void
  ): Promise<{ state: State; ok: boolean }> {
    if (changing) throw Object.assign(new Error('A choice change is running.'), { code: 'conflict' })
    changing = true
    state.choiceWarnings = []
    try {
      const path = await command()
      if (abort.signal.aborted) return { state: { ...state }, ok: false }
      const result = await run(path)
      if (!result || !('data' in result)) {
        startRefresh()
        return { state: { ...state }, ok: false }
      }
      onSuccess(result.data)
      const fresh = await readChoices(path, {
        timeoutMs: AFTER_CHANGE_TIMEOUT_MS,
        signal: abort.signal
      })
      if (abort.signal.aborted) return { state: { ...state }, ok: false }
      if ('data' in fresh) state = withChoices(state, fresh)
      startRefresh()
      return { state: { ...state }, ok: true }
    } finally {
      changing = false
    }
  }

  async function preflight(path: string, check: (choices: Choices) => boolean): Promise<boolean> {
    const fresh = await readChoices(path, {
      timeoutMs: PREFLIGHT_TIMEOUT_MS,
      signal: abort.signal
    })
    if (abort.signal.aborted) return false
    state = withChoices(state, fresh)
    if (!('data' in fresh) || !check(fresh.data)) {
      changed()
      return false
    }
    return true
  }

  orca.panels.handle('status.get', () => ({ ...state }))
  orca.panels.handle('status.read', () => {
    void read()
    return { ...state }
  })
  orca.panels.handle('scores.get', () => ({ ...scoresState }))
  orca.panels.handle('scores.read', (input) => {
    let force = false
    if (input !== undefined && input !== null) {
      const obj = asObject(input)
      if (obj.force !== undefined && typeof obj.force !== 'boolean') {
        throw invalidParams('Invalid force flag.')
      }
      force = obj.force === true
    }
    void readScoresFlow(force)
    return { ...scoresState }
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
    ensureFreshChoices()
    const { route, tier } = validRouteAndTier(input, state.data)
    if ((state.choices?.pins ?? []).some((pin) => samePinScope(pin, route, tier))) {
      throw invalidParams('A pin for this model and scope already exists.')
    }
    return mutateChoice(
      (path) => pinChoice(path, route, tier, { signal: abort.signal }),
      ({ warnings }) => {
        if (fitsState({ ...state, choiceWarnings: warnings })) state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.avoid', (input) => {
    ensureFreshChoices()
    const { route, tier } = validRouteAndTier(input, state.data)
    return mutateChoice(
      (path) => avoidChoice(path, route, tier, { signal: abort.signal }),
      ({ warnings }) => {
        if (fitsState({ ...state, choiceWarnings: warnings })) state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.limit', (input) => {
    ensureFreshChoices()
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
    return mutateChoice(
      async (path) => {
        const ok = await preflight(path, (fresh) =>
          sameJson(
            fresh.limits.filter((item) => item.pool === pool.pool && item.window === window),
            existing
          )
        )
        if (!ok) return null
        const note = existing[0]?.note ?? null
        return limitChoice(path, pool.pool, window, stopAt, note, { signal: abort.signal })
      },
      ({ warnings }) => {
        if (fitsState({ ...state, choiceWarnings: warnings })) state.choiceWarnings = warnings
      }
    )
  })
  orca.panels.handle('choices.remove', (input) => {
    ensureFreshChoices()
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
      async (path) => {
        const ok = await preflight(path, (fresh) =>
          [...fresh.pins, ...fresh.avoid, ...fresh.limits, ...fresh.notes].some((each) =>
            sameJson(each, item)
          )
        )
        if (!ok) return null
        return removeChoice(path, found.id, { signal: abort.signal })
      },
      ({ warnings }) => {
        if (fitsState({ ...state, choiceWarnings: warnings })) state.choiceWarnings = warnings
      }
    )
  })
  orca.commands.register('read', () => {
    void read()
  })
  orca.settings.onDidChange(({ key }) => {
    if (key === 'command') {
      scoresController?.abort()
      scoresState = { data: null, readAt: null, error: null, loading: false }
      orca.panels.post('scores.changed', {})
    }
    // A read that runs now can have the old command, so it reads one more time.
    if (key === 'command' && running) again = true
    else if (key === 'command') void read()
    else if (!running) void schedule()
  })

  stop = () => {
    abort.abort()
    scoresController?.abort()
    for (const run of leaderRuns) run.abort()
    clearTimeout(timer)
  }
  void read()
}

export function deactivate(): void {
  stop()
}
