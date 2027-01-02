import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, assert, test } from 'orca/testing'
import { choicesOutput, leaderOutput, output } from './fixture.ts'
import {
  avoidChoice,
  limitChoice,
  pinChoice,
  readChoices,
  readLeaders,
  readPriority,
  readStatus,
  removeChoice,
  setPriority,
  type ReadResult
} from './read.ts'

const folders: string[] = []
afterEach(() => {
  for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true })
})

/** A fake command: a shell script, after a check of its exact arguments. */
function fake(body: string, name = 'status'): string {
  const folder = mkdtempSync(join(tmpdir(), 'modelier-fake-'))
  folders.push(folder)
  const file = join(folder, 'fake modelier')
  writeFileSync(file, `#!/bin/sh\n[ "$*" = "${name} --json" ] || exit 9\n${body}\n`)
  chmodSync(file, 0o755)
  return file
}

const print = (value: unknown, exit = 0): string =>
  `cat <<'END'\n${JSON.stringify(value)}\nEND\nexit ${exit}`

const errorOf = (result: ReadResult<unknown>) => ('error' in result ? result.error : undefined)

/** A shell script cannot be the fake command on Windows. */
const shellTest = (name: string, fn: () => Promise<void>) => {
  if (process.platform !== 'win32') void test(name, fn)
}

shellTest('reads a good object, also with exit 3', async () => {
  for (const exit of [0, 3]) {
    const result = await readStatus(fake(print(output, exit)))
    assert.ok('data' in result)
    assert.equal(result.data.cells[0].primary?.model, 'bistro-petit')
    assert.equal(result.data.pools[0].windows[0].resetsAt, Date.parse('2030-01-06T00:00:00Z'))
    assert.equal(result.data.pools[0].source, 'orca')
    assert.equal(result.data.rules?.amber, 60)
  }
})

shellTest('takes the null values and both forms of a usage problem', async () => {
  const value = {
    ...output,
    pools: [{ ...output.pools[0], windows: [{ window: 'weekly', used_pct: null, resets_at: null }] }],
    cells: [{ ...output.cells[0], primary: null }],
    usage_problems: [
      { pool: 'bistro', reason: 'too_old' },
      { source: 'command 1', reason: 'command_failed' }
    ]
  }
  const result = await readStatus(fake(print(value, 3)))
  assert.ok('data' in result)
  assert.equal(result.data.cells[0].primary, null)
  assert.deepEqual(result.data.pools[0].windows[0], {
    window: 'weekly',
    usedPct: null,
    resetsAt: null
  })
  assert.deepEqual(
    result.data.problems.map((problem) => problem.name),
    ['bistro', 'command 1']
  )
})

shellTest('never copies standard error', async () => {
  const body = 'echo "/home/chef/policy.json chef@example.com" >&2\nexit 2'
  assert.deepEqual(errorOf(await readStatus(fake(body))), {
    kind: 'failed',
    message: 'modelier stopped with exit code 2.',
    value: 2
  })
})

shellTest('refuses an unknown schema and bad data', async () => {
  const unknown = errorOf(await readStatus(fake(print({ ...output, schema: 2 }))))
  assert.match(unknown?.message ?? '', /does not know/)
  assert.equal(unknown?.cause, 'unknown_schema')
  assert.equal(errorOf(await readStatus(fake('echo not-json')))?.kind, 'bad_data')
  assert.equal(errorOf(await readStatus(fake(print({ schema: 1 }))))?.kind, 'bad_data')
  assert.equal(errorOf(await readStatus(fake('exit 3')))?.kind, 'failed')
  assert.equal(errorOf(await readStatus(fake(print(output, 1))))?.kind, 'failed')
})

shellTest('stops a command that takes too long, also with a child that keeps the pipe', async () => {
  const started = Date.now()
  const result = await readStatus(fake('sleep 5 &\nsleep 5'), { timeoutMs: 200 })
  assert.equal(errorOf(result)?.kind, 'timeout')
  assert.equal(errorOf(result)?.value, 0)
  assert.ok(Date.now() - started < 4000)
})

shellTest('says when a command is not found or cannot run', async () => {
  assert.equal(errorOf(await readStatus('modelier-that-does-not-exist'))?.kind, 'not_found')
  const file = fake('exit 0')
  chmodSync(file, 0o644)
  assert.equal(errorOf(await readStatus(file))?.kind, 'not_runnable')
  assert.equal(errorOf(await readStatus('bad\0name'))?.kind, 'not_runnable')
})

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

/** A command with a child that writes a marker after a second, unless something stops it. */
function withChild(end: string) {
  const command = fake(
    `here=$(dirname "$0")\n(sleep 1; echo done > "$here/marker") &\necho $! > "$here/pid"\n: > "$here/started"\n${end}`
  )
  const folder = folders[folders.length - 1]
  return {
    command,
    pid: () => Number(readFileSync(join(folder, 'pid'), 'utf8')),
    marker: join(folder, 'marker'),
    started: join(folder, 'started')
  }
}

async function assertStopped(child: ReturnType<typeof withChild>): Promise<void> {
  assert.equal(alive(child.pid()), false)
  await pause(1200)
  assert.equal(existsSync(child.marker), false)
}

shellTest('stops the child of a command that takes too long', async () => {
  const child = withChild('wait')
  // Less than the second after which the child writes its marker.
  const result = await readStatus(child.command, { timeoutMs: 900 })
  assert.equal(errorOf(result)?.kind, 'timeout')
  await assertStopped(child)
})

shellTest('stops the child of a command when the read is stopped', async () => {
  const child = withChild('wait')
  const stop = new AbortController()
  const reading = readStatus(child.command, { signal: stop.signal })
  // A busy machine can need long to start the script, so the stop waits for the child.
  for (let tries = 0; tries < 500 && !existsSync(child.started); tries += 1) await pause(10)
  stop.abort()
  const result = await reading
  assert.equal(errorOf(result)?.kind, 'failed')
  await assertStopped(child)
})

shellTest('stops what a command leaves behind, and takes its answer at once', async () => {
  const child = withChild(print(output))
  const result = await readStatus(child.command, { timeoutMs: 5000 })
  assert.ok('data' in result)
  await assertStopped(child)
})

shellTest('does not start a command for a read that is already stopped', async () => {
  const child = withChild('wait')
  const stop = new AbortController()
  stop.abort()
  await readStatus(child.command, { signal: stop.signal })
  await pause(200)
  assert.throws(() => child.pid())
})

shellTest('stops a command that writes too much', async () => {
  const result = await readStatus(fake('head -c 1100000 /dev/zero\nsleep 5'))
  assert.match(errorOf(result)?.message ?? '', /too much data/)
})

/** A command that writes exactly these bytes. */
function bytes(content: Buffer): string {
  const command = fake('cat "$(dirname "$0")/bytes"')
  writeFileSync(join(folders[folders.length - 1], 'bytes'), content)
  return command
}

shellTest('refuses a byte that is not UTF-8, and takes text of more than one byte', async () => {
  const value = structuredClone(output)
  value.cells[0].primary.model = 'bistro-작은-é'
  const good = await readStatus(bytes(Buffer.from(JSON.stringify(value))))
  assert.ok('data' in good)
  assert.equal(good.data.cells[0].primary?.model, 'bistro-작은-é')

  const wrong = Buffer.from(JSON.stringify(output))
  wrong[wrong.indexOf('bistro-petit') + 1] = 0xff
  assert.deepEqual(errorOf(await readStatus(bytes(wrong))), {
    kind: 'bad_data',
    message: 'modelier did not return valid data.'
  })
})

shellTest('says that there is too much data above a limit', async () => {
  const value = { ...output, cells: Array(49).fill(output.cells[0]) }
  assert.deepEqual(errorOf(await readStatus(fake(print(value)))), {
    kind: 'bad_data',
    message: 'modelier returned too much data.',
    cause: 'too_much'
  })
})

shellTest('reads the leaders, also with exit 3', async () => {
  const good = await readLeaders(fake(print(leaderOutput), 'leader'))
  assert.ok('data' in good)
  assert.deepEqual(
    good.data.map((leader) => leader.model),
    ['bistro-grand', 'cellar-reserve']
  )
  const none = { ...leaderOutput, next: null, alternatives: [] }
  const result = await readLeaders(fake(print(none, 3), 'leader'))
  assert.ok('data' in result)
  assert.deepEqual(result.data, [])
})

shellTest('gives an error for a modelier or a policy without leaders', async () => {
  assert.equal(errorOf(await readLeaders(fake('exit 2', 'leader')))?.kind, 'failed')
  assert.equal(errorOf(await readLeaders(fake(print(output), 'leader')))?.kind, 'bad_data')
})

shellTest('reads the priority and lists from choices, defaulting to balance when absent', async () => {
  const saved = await readPriority(fake(print({ ...choicesOutput, priority: 'saving' }), 'choices'))
  assert.deepEqual(saved, { data: 'saving' })

  const full = {
    ...choicesOutput,
    pins: [{ id: 'p1', route: 'bistro/petit' }],
    notes: [{ id: 'n1', text: 'Keep calm' }]
  }
  const choices = await readChoices(fake(print(full), 'choices'))
  assert.ok('data' in choices)
  assert.equal(choices.data.pins[0].route, 'bistro/petit')
  assert.equal(choices.data.notes[0].text, 'Keep calm')

  const { priority: _, ...without } = choicesOutput
  const fallback = await readPriority(fake(print(without), 'choices'))
  assert.deepEqual(fallback, { data: 'balance' })

  assert.equal(errorOf(await readPriority(fake('exit 2', 'choices')))?.kind, 'failed')
})

shellTest('sets the priority without a shell and reports failures', async () => {
  for (const priority of ['performance', 'balance', 'saving'] as const) {
    const reply = { schema: 1, action: 'priority', file: 'choices.json', priority }
    const result = await setPriority(fake(print(reply), `choices priority ${priority}`), priority)
    assert.deepEqual(result, { data: priority })
  }
  const fail = fake('echo "/home/chef/choices.json" >&2\nexit 2', 'choices priority saving')
  assert.deepEqual(errorOf(await setPriority(fail, 'saving')), {
    kind: 'failed',
    message: 'modelier stopped with exit code 2.',
    value: 2
  })
  const slow = fake('sleep 5', 'choices priority saving')
  assert.equal(errorOf(await setPriority(slow, 'saving', { timeoutMs: 200 }))?.kind, 'timeout')
})

shellTest('runs pin, avoid, limit and remove without a shell and reports failures', async () => {
  const reply = (action: string) => print({ schema: 1, action, file: 'choices.json' })
  assert.deepEqual(
    await pinChoice(fake(reply('added'), 'choices pin bistro/petit'), 'bistro/petit', null),
    { data: 'added' }
  )
  assert.deepEqual(
    await pinChoice(
      fake(reply('added'), 'choices pin bistro/petit --tier standard'),
      'bistro/petit',
      'standard'
    ),
    { data: 'added' }
  )
  assert.deepEqual(
    await avoidChoice(
      fake(reply('added'), 'choices avoid --route bistro/petit'),
      'bistro/petit',
      null
    ),
    { data: 'added' }
  )
  assert.deepEqual(
    await avoidChoice(
      fake(reply('added'), 'choices avoid --route bistro/petit --tier fast'),
      'bistro/petit',
      'fast'
    ),
    { data: 'added' }
  )
  assert.deepEqual(
    await limitChoice(
      fake(reply('added'), 'choices limit bistro --window weekly --stop-at 80'),
      'bistro',
      'weekly',
      80
    ),
    { data: 'added' }
  )
  assert.deepEqual(
    await removeChoice(fake(reply('removed'), 'choices remove p1'), 'p1'),
    { data: 'removed' }
  )
  assert.equal(
    errorOf(await removeChoice(fake('echo "secret" >&2\nexit 2', 'choices remove p1'), 'p1'))?.kind,
    'failed'
  )
})
