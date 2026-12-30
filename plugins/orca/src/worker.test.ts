import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test, type TestWorker } from 'orca/testing'
import { output } from './fixture.ts'
import * as main from './worker.ts'

async function until(done: () => boolean): Promise<void> {
  for (let tries = 0; !done(); tries += 1) {
    assert.ok(tries < 500, 'the worker did not finish a read')
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
}

const updates = (worker: TestWorker) =>
  worker.host.callsOf('statusBar.update') as { id: string; text: string; tone: string }[]

async function run(
  body: (folder: string) => string,
  check: (worker: TestWorker, folder: string) => Promise<void>
): Promise<void> {
  const folder = mkdtempSync(join(tmpdir(), 'modelier-fake-'))
  const file = join(folder, 'modelier')
  writeFileSync(join(folder, 'status.json'), JSON.stringify(output))
  writeFileSync(file, `#!/bin/sh\n${body(folder)}\n`)
  chmodSync(file, 0o755)
  const worker = await mountWorker(main, { host: mockHost({ settings: { command: file } }) })
  try {
    await check(worker, folder)
    assert.deepEqual(worker.refusals, [])
  } finally {
    await worker.deactivate()
    rmSync(folder, { recursive: true, force: true })
  }
}

if (process.platform !== 'win32') {
  void test('reads at start, gives the panel the data and fills the status bar', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker) => {
        await until(() => updates(worker).length === 1)
        const state = await worker.request('status.get')
        assert.equal(state.data?.cells[0].primary?.model, 'bistro-petit')
        assert.equal(state.error, null)
        assert.equal(state.loading, false)
        assert.deepEqual(worker.posts, [{ event: 'status.changed', payload: {} }])
        assert.equal(updates(worker)[0].id, 'cell')
        assert.equal(updates(worker)[0].text, 'bistro-petit')
      }
    )
  })

  void test('runs one read at a time, for the button and for the status bar', async () => {
    await run(
      (folder) => `echo run >> "${folder}/runs"\nsleep 0.3\ncat "${folder}/status.json"`,
      async (worker, folder) => {
        assert.equal((await worker.request('status.read')).loading, true)
        await worker.command('read')
        await until(() => updates(worker).length === 1)
        assert.equal(readFileSync(join(folder, 'runs'), 'utf8'), 'run\n')

        await worker.command('read')
        await until(() => updates(worker).length === 2)
        assert.equal(readFileSync(join(folder, 'runs'), 'utf8'), 'run\nrun\n')
      }
    )
  })

  void test('keeps the last good data when a read fails', async () => {
    await run(
      (folder) => `[ -f "${folder}/broken" ] && exit 2\ncat "${folder}/status.json"`,
      async (worker, folder) => {
        await until(() => updates(worker).length === 1)
        const first = await worker.request('status.get')
        writeFileSync(join(folder, 'broken'), '')
        await worker.request('status.read')
        await until(() => updates(worker).length === 2)
        const state = await worker.request('status.get')
        assert.equal(state.error?.kind, 'failed')
        assert.deepEqual(state.data, first.data)
        assert.equal(state.readAt, first.readAt)
      }
    )
  })

  void test('keeps the last good data when a read gives a wrong type', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await until(() => updates(worker).length === 1)
        const first = await worker.request('status.get')
        const wrong = JSON.stringify(output).replace('"used_pct":17', '"used_pct":"99"')
        writeFileSync(join(folder, 'status.json'), wrong)
        await worker.request('status.read')
        await until(() => updates(worker).length === 2)
        const state = await worker.request('status.get')
        assert.equal(state.error?.kind, 'bad_data')
        assert.deepEqual(state.data, first.data)
        assert.equal(state.readAt, first.readAt)
      }
    )
  })

  void test('stops the process group of a running read when Orca stops the worker', async () => {
    await run(
      (folder) => `sleep 30 &\necho $! > "${folder}/pid"\nwait`,
      async (worker, folder) => {
        const file = join(folder, 'pid')
        await until(() => existsSync(file) && readFileSync(file, 'utf8').endsWith('\n'))
        const pid = Number(readFileSync(file, 'utf8'))
        await worker.deactivate()
        await until(() => {
          try {
            process.kill(pid, 0)
            return false
          } catch {
            return true
          }
        })
      }
    )
  })
}
