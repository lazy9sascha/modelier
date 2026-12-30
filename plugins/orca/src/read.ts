// Runs `<command> status --json` without a shell, in its own process group. Standard error is
// discarded, because it can contain a path or an account.
import { spawn, type ChildProcess } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { ReadError, Status } from './protocol.ts'
import { parseStatus, TooMuch, UnknownSchema } from './status.ts'

export type ReadResult = { data: Status } | { error: ReadError }

export const TIMEOUT_MS = 60_000
/** Orca refuses a larger answer to a panel. */
const MAX_BYTES = 1024 * 1024
/** Windows has no process group. There only the first process stops. */
const GROUP = process.platform !== 'win32'

function fail(kind: ReadError['kind'], message: string): ReadResult {
  return { error: { kind, message } }
}

const TOO_MUCH = fail('bad_data', 'modelier returned too much data.')

/** `spawn` does not expand `~`, and people type it in a path. */
function expandHome(command: string): string {
  return command.startsWith('~/') ? join(homedir(), command.slice(2)) : command
}

function startError(error: unknown): ReadResult {
  return (error as { code?: unknown }).code === 'ENOENT'
    ? fail('not_found', 'The modelier command was not found.')
    : fail('not_runnable', 'Orca cannot run the modelier command.')
}

/** Stops the command and each process that it started. */
function kill(child: ChildProcess): void {
  try {
    if (GROUP && child.pid) process.kill(-child.pid, 'SIGKILL')
    else child.kill('SIGKILL')
  } catch {
    // The group has already stopped.
  }
}

/** Waits until the group has no process, for one second at most. */
async function groupStopped(pid: number): Promise<void> {
  if (!GROUP) return
  for (let tries = 0; tries < 100; tries += 1) {
    try {
      process.kill(-pid, 0)
    } catch {
      return
    }
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
}

function outcome(code: number | null, stdout: Buffer): ReadResult {
  // Exit 3 means that no cell has a route. Its object is still good data.
  if (code === 0 || (code === 3 && stdout.length > 0)) {
    try {
      // A wrong byte must not become a replacement character in a name.
      return { data: parseStatus(new TextDecoder('utf-8', { fatal: true }).decode(stdout)) }
    } catch (problem) {
      if (problem instanceof TooMuch) return TOO_MUCH
      return fail(
        'bad_data',
        problem instanceof UnknownSchema
          ? 'modelier returned a data format that this plugin does not know.'
          : 'modelier did not return valid data.'
      )
    }
  }
  const exit = code === null ? '' : ` with exit code ${code}`
  return fail('failed', `modelier stopped${exit}.`)
}

export function readStatus(
  command: string,
  options: { timeoutMs?: number; signal?: AbortSignal } = {}
): Promise<ReadResult> {
  const { timeoutMs = TIMEOUT_MS, signal } = options
  const aborted = fail('failed', 'The read was stopped.')
  if (signal?.aborted) return Promise.resolve(aborted)

  return new Promise((resolve) => {
    let child: ChildProcess
    try {
      child = spawn(expandHome(command), ['status', '--json'], {
        cwd: homedir(),
        detached: GROUP,
        stdio: ['ignore', 'pipe', 'ignore'],
        windowsHide: true
      })
    } catch (error) {
      return resolve(startError(error))
    }

    const chunks: Buffer[] = []
    let bytes = 0
    let stopped: ReadResult | undefined

    const stop = (result: ReadResult) => {
      if (stopped) return
      stopped = result
      kill(child)
      child.stdout?.destroy()
    }
    const onAbort = () => stop(aborted)
    const seconds = Math.round(timeoutMs / 1000)
    const timer = setTimeout(
      () => stop(fail('timeout', `modelier did not answer in ${seconds} seconds.`)),
      timeoutMs
    )
    signal?.addEventListener('abort', onAbort)
    const finish = (result: ReadResult) => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      resolve(result)
    }

    child.stdout?.on('data', (chunk: Buffer) => {
      bytes += chunk.length
      if (bytes > MAX_BYTES) stop(TOO_MUCH)
      else chunks.push(chunk)
    })
    // A process that the command leaves behind stops with it, so it cannot overlap the next read.
    child.on('exit', () => kill(child))
    child.on('error', (error) => {
      if (child.pid === undefined) finish(startError(error))
    })
    child.on('close', (code) => {
      const { pid } = child
      if (pid === undefined) return
      void groupStopped(pid).then(() =>
        finish(stopped ?? outcome(code, Buffer.concat(chunks)))
      )
    })
  })
}
