// Runs `<command> status --json` without a shell. Standard error is never read into a message,
// because it can contain a path or an account.
import { execFile } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { ReadError, Status } from './protocol.ts'
import { parseStatus, UnknownSchema } from './status.ts'

export type ReadResult = { data: Status } | { error: ReadError }

export const TIMEOUT_MS = 60_000
/** Orca refuses a larger answer to a panel. */
const MAX_BYTES = 1024 * 1024

function fail(kind: ReadError['kind'], message: string): ReadResult {
  return { error: { kind, message } }
}

/** `execFile` does not expand `~`, and people type it in a path. */
function expandHome(command: string): string {
  return command.startsWith('~/') ? join(homedir(), command.slice(2)) : command
}

export function readStatus(
  command: string,
  options: { timeoutMs?: number; signal?: AbortSignal } = {}
): Promise<ReadResult> {
  const timeoutMs = options.timeoutMs ?? TIMEOUT_MS
  const cannotRun = fail('not_runnable', 'Orca cannot run the modelier command.')

  return new Promise((resolve) => {
    const done = (error: (Error & { code?: unknown; killed?: boolean }) | null, stdout: string) => {
      const code = error?.code
      if (code === 'ENOENT') return resolve(fail('not_found', 'The modelier command was not found.'))
      if (code === 'EACCES' || code === 'EPERM') return resolve(cannotRun)
      if (code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER') {
        return resolve(fail('bad_data', 'modelier returned too much data.'))
      }
      if (error?.killed) {
        const seconds = Math.round(timeoutMs / 1000)
        return resolve(fail('timeout', `modelier did not answer in ${seconds} seconds.`))
      }
      // Exit 3 means that no cell has a route. Its object is still good data.
      if (!error || code === 3) {
        try {
          return resolve({ data: parseStatus(stdout) })
        } catch (problem) {
          if (problem instanceof UnknownSchema) {
            return resolve(
              fail('bad_data', 'modelier returned a data format that this plugin does not know.')
            )
          }
          if (!error) return resolve(fail('bad_data', 'modelier did not return valid data.'))
        }
      }
      const exit = typeof code === 'number' ? ` with exit code ${code}` : ''
      resolve(fail('failed', `modelier stopped${exit}.`))
    }

    try {
      const child = execFile(
        expandHome(command),
        ['status', '--json'],
        {
          cwd: homedir(),
          encoding: 'utf8',
          timeout: timeoutMs,
          killSignal: 'SIGKILL',
          maxBuffer: MAX_BYTES,
          signal: options.signal,
          windowsHide: true
        },
        done
      )
      child.stdin?.on('error', () => {})
      child.stdin?.end()
    } catch {
      resolve(cannotRun)
    }
  })
}
