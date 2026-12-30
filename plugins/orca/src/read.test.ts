import { chmodSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, assert, test } from 'orca/testing'
import { output } from './fixture.ts'
import { readStatus, type ReadResult } from './read.ts'

const folders: string[] = []
afterEach(() => {
  for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true })
})

/** A fake command: a shell script, after a check of its two arguments. */
function fake(body: string): string {
  const folder = mkdtempSync(join(tmpdir(), 'modelier-fake-'))
  folders.push(folder)
  const file = join(folder, 'fake modelier')
  writeFileSync(file, `#!/bin/sh\n[ "$*" = "status --json" ] || exit 9\n${body}\n`)
  chmodSync(file, 0o755)
  return file
}

const print = (value: unknown, exit = 0): string =>
  `cat <<'END'\n${JSON.stringify(value)}\nEND\nexit ${exit}`

const errorOf = (result: ReadResult) => ('error' in result ? result.error : undefined)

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
    message: 'modelier stopped with exit code 2.'
  })
})

shellTest('refuses an unknown schema and bad data', async () => {
  const unknown = errorOf(await readStatus(fake(print({ ...output, schema: 2 }))))
  assert.match(unknown?.message ?? '', /does not know/)
  assert.equal(errorOf(await readStatus(fake('echo not-json')))?.kind, 'bad_data')
  assert.equal(errorOf(await readStatus(fake(print({ schema: 1 }))))?.kind, 'bad_data')
  assert.equal(errorOf(await readStatus(fake('exit 3')))?.kind, 'failed')
  assert.equal(errorOf(await readStatus(fake(print(output, 1))))?.kind, 'failed')
})

shellTest('stops a command that takes too long, also with a child that keeps the pipe', async () => {
  const started = Date.now()
  const result = await readStatus(fake('sleep 5 &\nsleep 5'), { timeoutMs: 200 })
  assert.equal(errorOf(result)?.kind, 'timeout')
  assert.ok(Date.now() - started < 4000)
})

shellTest('says when a command is not found or cannot run', async () => {
  assert.equal(errorOf(await readStatus('modelier-that-does-not-exist'))?.kind, 'not_found')
  const file = fake('exit 0')
  chmodSync(file, 0o644)
  assert.equal(errorOf(await readStatus(file))?.kind, 'not_runnable')
  assert.equal(errorOf(await readStatus('bad\0name'))?.kind, 'not_runnable')
})
