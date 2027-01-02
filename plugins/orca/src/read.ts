// Runs `<command> status|leader|choices ... --json` without a shell, in its own process
// group. Standard error is discarded, because it can contain a path or an account.
import { spawn, type ChildProcess } from 'node:child_process'
import { homedir } from 'node:os'
import { join } from 'node:path'
import type { Choices, Leader, Priority, ReadError, Status } from './protocol.ts'
import {
  parseChoiceAction,
  parseChoices,
  parseLeaders,
  parsePriority,
  parseStatus,
  TooMuch,
  UnknownSchema
} from './status.ts'

export type ReadResult<T = Status> = { data: T } | { error: ReadError }
type Failed = { error: ReadError }
type Options = { timeoutMs?: number; signal?: AbortSignal }

export const TIMEOUT_MS = 60_000
/** Orca refuses a larger answer to a panel. */
const MAX_BYTES = 1024 * 1024
/** Windows has no process group. There only the first process stops. */
const GROUP = process.platform !== 'win32'

function fail(
  kind: ReadError['kind'],
  message: string,
  more: Pick<ReadError, 'value' | 'cause'> = {}
): Failed {
  return { error: { kind, message, ...more } }
}

export const TOO_MUCH = fail('bad_data', 'modelier returned too much data.', { cause: 'too_much' })

/** `spawn` does not expand `~`, and people type it in a path. */
function expandHome(command: string): string {
  return command.startsWith('~/') ? join(homedir(), command.slice(2)) : command
}

function startError(error: unknown): Failed {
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

function outcome<T>(
  code: number | null,
  stdout: Buffer,
  parse: (output: string) => T
): ReadResult<T> {
  // Exit 3 means that no cell has a route, or no leader is next. The object is still good data.
  if (code === 0 || (code === 3 && stdout.length > 0)) {
    try {
      // A wrong byte must not become a replacement character in a name.
      return { data: parse(new TextDecoder('utf-8', { fatal: true }).decode(stdout)) }
    } catch (problem) {
      if (problem instanceof TooMuch) return TOO_MUCH
      if (problem instanceof UnknownSchema) {
        const message = 'modelier returned a data format that this plugin does not know.'
        return fail('bad_data', message, { cause: 'unknown_schema' })
      }
      return fail('bad_data', 'modelier did not return valid data.')
    }
  }
  if (code === null) return fail('failed', 'modelier stopped.')
  return fail('failed', `modelier stopped with exit code ${code}.`, { value: code })
}

export function readStatus(command: string, options: Options = {}): Promise<ReadResult> {
  return run(command, ['status', '--json'], parseStatus, options)
}

export function readLeaders(command: string, options: Options = {}): Promise<ReadResult<Leader[]>> {
  return run(command, ['leader', '--json'], parseLeaders, options)
}

export function readChoices(command: string, options: Options = {}): Promise<ReadResult<Choices>> {
  return run(command, ['choices', '--json'], parseChoices, options)
}

export function readPriority(command: string, options: Options = {}): Promise<ReadResult<Priority>> {
  return run(command, ['choices', '--json'], parsePriority, options)
}

export function setPriority(
  command: string,
  priority: Priority,
  options: Options = {}
): Promise<ReadResult<Priority>> {
  return run(command, ['choices', 'priority', priority, '--json'], parsePriority, options)
}

export function pinChoice(
  command: string,
  route: string,
  tier: string | null,
  options: Options = {}
): Promise<ReadResult<string>> {
  const args = tier
    ? ['choices', 'pin', route, '--tier', tier, '--json']
    : ['choices', 'pin', route, '--json']
  return run(command, args, parseChoiceAction, options)
}

export function avoidChoice(
  command: string,
  route: string,
  tier: string | null,
  options: Options = {}
): Promise<ReadResult<string>> {
  const args = tier
    ? ['choices', 'avoid', '--route', route, '--tier', tier, '--json']
    : ['choices', 'avoid', '--route', route, '--json']
  return run(command, args, parseChoiceAction, options)
}

export function limitChoice(
  command: string,
  pool: string,
  window: string,
  stopAt: number,
  options: Options = {}
): Promise<ReadResult<string>> {
  return run(
    command,
    ['choices', 'limit', pool, '--window', window, '--stop-at', String(stopAt), '--json'],
    parseChoiceAction,
    options
  )
}

export function removeChoice(
  command: string,
  id: string,
  options: Options = {}
): Promise<ReadResult<string>> {
  return run(command, ['choices', 'remove', id, '--json'], parseChoiceAction, options)
}

function run<T>(
  command: string,
  args: string[],
  parse: (output: string) => T,
  options: Options
): Promise<ReadResult<T>> {
  const { timeoutMs = TIMEOUT_MS, signal } = options
  const aborted = fail('failed', 'The read was stopped.')
  if (signal?.aborted) return Promise.resolve(aborted)

  return new Promise((resolve) => {
    let child: ChildProcess
    try {
      child = spawn(expandHome(command), args, {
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
    let stopped: Failed | undefined

    const stop = (result: Failed) => {
      if (stopped) return
      stopped = result
      kill(child)
      child.stdout?.destroy()
    }
    const onAbort = () => stop(aborted)
    const seconds = Math.round(timeoutMs / 1000)
    const late = fail('timeout', `modelier did not answer in ${seconds} seconds.`, {
      value: seconds
    })
    const timer = setTimeout(() => stop(late), timeoutMs)
    signal?.addEventListener('abort', onAbort)
    const finish = (result: ReadResult<T>) => {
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
        finish(stopped ?? outcome(code, Buffer.concat(chunks), parse))
      )
    })
  })
}
