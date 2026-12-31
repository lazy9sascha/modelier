// Reads the status and the leaders on a timer and on request. It keeps the result in memory only.
import type { OrcaWorkerApi } from 'orca/worker'
import { BAR_ITEM, barItem } from './bar.ts'
import type { State } from './protocol.ts'
import { readLeaders, readStatus } from './read.ts'

const DEFAULT_MINUTES = 10
const MIN_MINUTES = 5
const MAX_MINUTES = 1440

let stop = (): void => {}

export default function activate(orca: OrcaWorkerApi): void {
  const state: State = { data: null, leaders: null, readAt: null, error: null, loading: false }
  const abort = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let running = false
  let again = false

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

  /** One read at a time. */
  async function read(): Promise<void> {
    if (running || abort.signal.aborted) return
    running = true
    state.loading = true
    clearTimeout(timer)
    do {
      again = false
      const path = await command()
      const [result, leaders] = await Promise.all([
        readStatus(path, { signal: abort.signal }),
        readLeaders(path, { signal: abort.signal })
      ])
      if (abort.signal.aborted) return
      if ('data' in result) {
        state.data = result.data
        // A failed leader read is not an error: an older modelier or policy has no leaders. The
        // old leaders do not go with the new data.
        state.leaders = 'data' in leaders ? leaders.data : null
        state.readAt = Date.now()
        state.error = null
      } else {
        state.error = result.error
      }
    } while (again)
    running = false
    state.loading = false
    orca.panels.post('status.changed', {})
    await showBar()
    await schedule()
  }

  orca.panels.handle('status.get', () => ({ ...state }))
  orca.panels.handle('status.read', () => {
    void read()
    return { ...state }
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
    clearTimeout(timer)
  }
  void read()
}

export function deactivate(): void {
  stop()
}
