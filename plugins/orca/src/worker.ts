// Reads the status and the leaders on a timer and on request. It keeps the result in memory only.
// The status shows as soon as it is there. The leaders follow when their command ends.
import type { OrcaWorkerApi } from 'orca/worker'
import { BAR_ITEM, barItem } from './bar.ts'
import { isPriority, type Leader, type State, type Status } from './protocol.ts'
import { readLeaders, readPriority, readStatus, setPriority, TOO_MUCH, type ReadResult } from './read.ts'
import { fits } from './size.ts'

const DEFAULT_MINUTES = 10
const MIN_MINUTES = 5
const MAX_MINUTES = 1440

let stop = (): void => {}

export default function activate(orca: OrcaWorkerApi): void {
  const state: State = {
    data: null, leaders: null, priority: null, readAt: null, error: null, loading: false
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

  /** Adds the leaders of one read, if the data of that read still shows. */
  async function addLeaders(data: Status, leaders: Promise<ReadResult<Leader[]>>): Promise<void> {
    const result = await leaders
    // A failed leader read is not an error: an older modelier or policy has no leaders.
    if (abort.signal.aborted || state.data !== data || !('data' in result)) return
    if (!fits(data, result.data)) {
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
        readPriority(path, { signal: abort.signal })
      ])
      if (abort.signal.aborted) return
      if (again) continue
      state.priority = 'data' in choice ? choice.data : null
      const result = 'data' in answer && !fits(answer.data) ? TOO_MUCH : answer
      if ('data' in result) {
        shownRun?.abort()
        shownRun = run
        state.data = result.data
        // The old leaders do not go with the new data.
        state.leaders = null
        state.readAt = Date.now()
        state.error = null
        void addLeaders(result.data, leaders)
      } else {
        run.abort()
        state.error = result.error
      }
    } while (again)
    running = false
    state.loading = false
    changed()
    await showBar()
    await schedule()
  }

  orca.panels.handle('status.get', () => ({ ...state }))
  orca.panels.handle('status.read', () => {
    void read()
    return { ...state }
  })
  orca.panels.handle('priority.set', async (input) => {
    const value = typeof input === 'object' && input !== null ? (input as { priority?: unknown }).priority : undefined
    if (!isPriority(value)) throw Object.assign(new Error('Invalid priority.'), { code: 'invalid_params' })
    if (changing) throw Object.assign(new Error('A priority change is running.'), { code: 'conflict' })
    changing = true
    try {
      const path = await command()
      if (abort.signal.aborted) return { state: { ...state }, ok: false }
      const result = await setPriority(path, value, { signal: abort.signal })
      if (!('data' in result)) return { state: { ...state }, ok: false }
      state.priority = result.data
      if (running) again = true
      else void read()
      return { state: { ...state }, ok: true }
    } finally { changing = false }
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
