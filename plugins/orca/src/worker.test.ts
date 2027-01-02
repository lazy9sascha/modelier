import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test, type TestWorker } from 'orca/testing'
import { choicesOutput, leaderOutput, output } from './fixture.ts'
import type { Priority, State } from './protocol.ts'
import { LIMITS } from './status.ts'
import * as main from './worker.ts'

async function until(done: () => boolean): Promise<void> {
  for (let tries = 0; !done(); tries += 1) {
    assert.ok(tries < 500, 'the worker did not finish a read')
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
}

const updates = (worker: TestWorker) =>
  worker.host.callsOf('statusBar.update') as { id: string; text: string; tone: string }[]

/** A read posts one time for the status, and one more time when it adds the leaders. */
const posted = (worker: TestWorker, count: number) => until(() => worker.posts.length === count)

/** The process stops. */
const gone = (pid: number) =>
  until(() => {
    try {
      process.kill(pid, 0)
      return false
    } catch {
      return true
    }
  })

async function run(
  body: (folder: string) => string,
  check: (worker: TestWorker, folder: string) => Promise<void>
): Promise<void> {
  const folder = mkdtempSync(join(tmpdir(), 'modelier-fake-'))
  const file = join(folder, 'modelier')
  writeFileSync(join(folder, 'status.json'), JSON.stringify(output))
  writeFileSync(join(folder, 'big.json'), JSON.stringify(output))
  writeFileSync(join(folder, 'leader.json'), JSON.stringify(leaderOutput))
  writeFileSync(join(folder, 'choices.json'), JSON.stringify(choicesOutput))
  // `body` is the status command. The leader and choices commands fail without their files.
  const leader = `[ "$1" = leader ] && { cat "${folder}/leader.json" || exit 2; exit 0; }`
  const choices = `[ "$1" = choices ] && { cat "${folder}/choices.json" || exit 2; exit 0; }`
  writeFileSync(file, `#!/bin/sh\n${leader}\n${choices}\n${body(folder)}\n`)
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
        await posted(worker, 2)
        await until(() => updates(worker).length === 1)
        const state = await worker.request('status.get')
        assert.equal(state.data?.cells[0].primary?.model, 'bistro-petit')
        assert.equal(state.leaders?.length, 2)
        assert.equal(state.priority, 'balance')
        assert.deepEqual(state.choices, { pins: [], avoid: [], limits: [], notes: [] })
        assert.equal(state.error, null)
        assert.equal(state.loading, false)
        const post = { event: 'status.changed', payload: {} }
        assert.deepEqual(worker.posts, [post, post])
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
        await posted(worker, 2)
        const first = await worker.request('status.get')
        assert.equal(first.leaders?.length, 2)
        writeFileSync(join(folder, 'broken'), '')
        // The leader command still works. Its new answer must not go with the old data.
        const other = JSON.stringify(leaderOutput).replaceAll('bistro-grand', 'bistro-other')
        writeFileSync(join(folder, 'leader.json'), other)
        await worker.request('status.read')
        await until(() => updates(worker).length === 2)
        const state = await worker.request('status.get')
        assert.equal(state.error?.kind, 'failed')
        assert.deepEqual(state.data, first.data)
        assert.deepEqual(state.leaders, first.leaders)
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

  void test('gives the leaders, and drops them without an error when their read fails', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const first = await worker.request('status.get')
        assert.deepEqual(
          first.leaders?.map((leader) => leader.model),
          ['bistro-grand', 'cellar-reserve']
        )
        rmSync(join(folder, 'leader.json'))
        await worker.request('status.read')
        await until(() => updates(worker).length === 2)
        // A failed leader read adds no second post.
        await new Promise((resolve) => setTimeout(resolve, 200))
        assert.equal(worker.posts.length, 3)
        const state = await worker.request('status.get')
        assert.equal(state.leaders, null)
        assert.equal(state.error, null)
        assert.deepEqual(state.data, first.data)
        assert.equal(updates(worker)[1].tone, updates(worker)[0].tone)
      }
    )
  })

  void test('runs the two commands at the same time', async () => {
    await run(
      // The status waits for the mark of the leader command, so one after the other never ends.
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await until(() => updates(worker).length === 1)
        const script = [
          '#!/bin/sh',
          `: > "${folder}/$1.started"`,
          'other=status; [ "$1" = status ] && other=leader',
          `while [ ! -e "${folder}/$other.started" ]; do sleep 0.01; done`,
          `cat "${folder}/$1.json"`
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))
        const before = worker.posts.length
        await worker.request('status.read')
        await posted(worker, before + 2)
        const state = await worker.request('status.get')
        assert.equal(state.error, null)
        assert.equal(state.leaders?.length, 2)
      }
    )
  })

  /** A leader command that waits for the file `go`. It writes its process ID first. */
  const slow = (folder: string): string =>
    [
      '#!/bin/sh',
      'if [ "$1" = leader ]; then',
      `  echo $$ >> "${folder}/leader.pids"`,
      `  while [ ! -e "${folder}/go" ]; do sleep 0.01; done`,
      `  cat "${folder}/leader.json"`,
      'else',
      `  cat "${folder}/status.json"`,
      'fi'
    ].join('\n')
  const pids = (folder: string): number[] =>
    existsSync(join(folder, 'leader.pids'))
      ? readFileSync(join(folder, 'leader.pids'), 'utf8').trim().split('\n').map(Number)
      : []

  /** Runs `check` after a first read without leaders, and with a slow leader command after it. */
  const withSlowLeader = (check: (worker: TestWorker, folder: string) => Promise<void>) =>
    run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        writeFileSync(join(folder, 'modelier'), slow(folder))
        await worker.request('status.read')
        await posted(worker, 3)
        await until(() => pids(folder).length === 1)
        await check(worker, folder)
      }
    )

  void test('publishes the status while the leader command runs, and adds the leaders', async () => {
    await withSlowLeader(async (worker, folder) => {
      await until(() => updates(worker).length === 2)
      const early = await worker.request('status.get')
      assert.equal(early.data?.cells[0].primary?.model, 'bistro-petit')
      // Not the leaders of the read before.
      assert.equal(early.leaders, null)
      assert.equal(early.loading, false)
      assert.equal(early.error, null)

      writeFileSync(join(folder, 'go'), '')
      await posted(worker, 4)
      const late = await worker.request('status.get')
      assert.equal(late.leaders?.length, 2)
      // The time of the status, not of the leaders.
      assert.equal(late.readAt, early.readAt)
      assert.deepEqual(late.data, early.data)
    })
  })

  void test('reads again while a leader command runs, and drops the old one', async () => {
    await withSlowLeader(async (worker, folder) => {
      const [old] = pids(folder)
      await worker.request('status.read')
      await posted(worker, 4)
      await gone(old)
      await until(() => pids(folder).length === 2)
      assert.equal((await worker.request('status.get')).leaders, null)

      writeFileSync(join(folder, 'go'), '')
      await posted(worker, 5)
      assert.equal((await worker.request('status.get')).leaders?.length, 2)
    })
  })

  void test('stops a leader command that runs after the status, when Orca stops the worker', async () => {
    await withSlowLeader(async (worker, folder) => {
      const [pid] = pids(folder)
      await worker.deactivate()
      await gone(pid)
    })
  })

  void test('stops the process group of a running read when Orca stops the worker', async () => {
    await run(
      (folder) => `sleep 30 &\necho $! > "${folder}/pid"\nwait`,
      async (worker, folder) => {
        const file = join(folder, 'pid')
        await until(() => existsSync(file) && readFileSync(file, 'utf8').endsWith('\n'))
        const pid = Number(readFileSync(file, 'utf8'))
        await worker.deactivate()
        await gone(pid)
      }
    )
  })

  /** The bytes that Orca counts for an answer, written again here to check the worker. */
  function counted(value: unknown): number {
    if (typeof value === 'string') return Buffer.byteLength(value)
    if (typeof value === 'number') return 8
    if (typeof value !== 'object' || value === null) return 1
    if (Array.isArray(value)) return value.reduce((sum, item) => sum + 4 + counted(item), 8)
    return Object.entries(value).reduce(
      (sum, [key, item]) => sum + 4 + counted(key) + counted(item),
      0
    )
  }
  /** Lists and objects. Orca refuses an answer with more than 10,000. */
  const objects = (value: unknown): number =>
    typeof value === 'object' && value !== null
      ? Object.values(value).reduce<number>((sum, item) => sum + objects(item), 1)
      : 0

  const numbered = <T,>(count: number, make: (number: number) => T): T[] =>
    Array.from({ length: count }, (_, index) => make(index))
  /** The longest permitted text, with three bytes for most characters. */
  const long = (number: number) => `${number}-`.padEnd(LIMITS.text, '작')

  /** The most leaders, each with the longest texts. */
  function mostLeaders() {
    const leader = (i: number) => ({
      ...leaderOutput.next,
      pool: long(i),
      route: long(i),
      agent: long(i),
      model: long(i),
      effort: long(i)
    })
    return { ...leaderOutput, next: leader(0), alternatives: numbered(LIMITS.routes, leader) }
  }

  /** The most objects, with short texts. */
  function mostObjects() {
    const [cell] = output.cells
    const [pool] = output.pools
    return {
      ...output,
      pools: numbered(LIMITS.pools, () => ({ ...pool, plan: 'x'.repeat(24), windows: [pool.windows[0]] })),
      cells: numbered(LIMITS.cells, () => ({
        ...cell,
        warnings: numbered(LIMITS.warnings, () => 'w'),
        alternatives: numbered(LIMITS.routes, () => cell.primary),
        rejected: numbered(LIMITS.routes, () => cell.rejected[0])
      })),
      usage_problems: numbered(LIMITS.problems, () => ({ pool: 'bistro', reason: 'too_old' }))
    }
  }

  /**
   * An output of exactly `bytes` bytes, almost all of it in texts that the panel gets too. So the
   * answer to the panel is close to the output, or larger.
   */
  function outputOf(bytes: number): string {
    const [cell] = output.cells
    const texts = numbered(LIMITS.cells * LIMITS.warnings, () => '')
    const windows = numbered(LIMITS.windows, (i) => ({
      window: long(i),
      used_pct: 1,
      resets_at: null
    }))
    const make = () => ({
      ...output,
      pools: [{ ...output.pools[0], reason: '', windows }],
      cells: numbered(LIMITS.cells, (i) => ({
        ...cell,
        tier: long(i),
        domain: long(i),
        primary: null,
        rejected: [],
        warnings: texts.slice(i * LIMITS.warnings, (i + 1) * LIMITS.warnings)
      })),
      usage_problems: numbered(LIMITS.problems, (i) => ({ pool: long(i), reason: long(i) }))
    })
    let room = bytes - Buffer.byteLength(JSON.stringify(make()))
    for (let i = 0; i < texts.length && room > 0; i += 1) {
      const wide = Math.min(LIMITS.text, Math.floor(room / 3))
      texts[i] = '작'.repeat(wide) + (wide < LIMITS.text ? 'a'.repeat(Math.min(room - wide * 3, LIMITS.text - wide)) : '')
      room -= Buffer.byteLength(texts[i])
    }
    assert.equal(room, 0)
    return JSON.stringify(make())
  }

  /** The answer after a read of these two outputs. */
  async function answer(
    status: string,
    leader: unknown,
    check: (state: State, logs: readonly string[]) => void
  ) {
    await run(
      (folder) => `cat "${folder}/big.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        writeFileSync(join(folder, 'big.json'), status)
        writeFileSync(join(folder, 'leader.json'), JSON.stringify(leader))
        const before = worker.posts.length
        await worker.request('status.read')
        await until(() => updates(worker).length === 2)
        // The leader command ended when the leaders are there or the worker says why not. A status
        // that the worker refuses stops its leader command.
        if ((await worker.request('status.get')).error === null) {
          await until(() => worker.posts.length === before + 2 || worker.logs.length === 1)
        }
        const state = await worker.request('status.get')
        assert.ok(counted(state) <= 1024 * 1024, `the answer has ${counted(state)} bytes`)
        assert.ok(objects(state) <= 10_000, `the answer has ${objects(state)} objects`)
        check(state, worker.logs)
      }
    )
  }

  void test('sends the leaders only if the answer with them stays in the limit', async () => {
    const leaders = mostLeaders()
    // Each of the two is small enough, and both together are too.
    await answer(outputOf(600_000), leaders, (state) => {
      assert.equal(state.leaders?.length, LIMITS.routes + 1)
    })
    // Both commands stay in the limit of the reader, but their sum is above the limit of Orca.
    await answer(outputOf(1_000_000), leaders, (state, logs) => {
      assert.match(logs.join(), /leaders do not show/)
      assert.ok(state.data)
      assert.equal(state.leaders, null)
      assert.equal(state.error, null)
    })
    await answer(JSON.stringify(mostObjects()), leaders, (state) => {
      assert.equal(state.data?.cells.length, LIMITS.cells)
    })
  })

  void test('refuses a status that alone would make the answer too large', async () => {
    // The reader takes this output, so no limit on the leaders can keep the answer small.
    await answer(outputOf(1024 * 1024), leaderOutput, (state) => {
      assert.equal(state.error?.cause, 'too_much')
      assert.equal(state.data?.cells.length, 1)
    })
  })

  void test('reads the priority and choices, defaults without priority, and hides on failure', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const { priority: _, ...without } = choicesOutput
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(without))
        await worker.request('status.read')
        await posted(worker, 4)
        assert.equal((await worker.request('status.get')).priority, 'balance')

        writeFileSync(
          join(folder, 'choices.json'),
          JSON.stringify({
            ...choicesOutput,
            priority: 'saving',
            pins: [{ id: 'p1', route: 'bistro/petit' }]
          })
        )
        await worker.request('status.read')
        await posted(worker, 6)
        const loaded = await worker.request('status.get')
        assert.equal(loaded.priority, 'saving')
        assert.equal(loaded.choices?.pins[0].id, 'p1')

        rmSync(join(folder, 'choices.json'))
        await worker.request('status.read')
        await posted(worker, 8)
        const state = await worker.request('status.get')
        assert.equal(state.priority, null)
        assert.equal(state.choices, null)
        assert.equal(state.data?.cells[0].primary?.model, 'bistro-petit')
        assert.equal(state.error, null)
      }
    )
  })

  void test('changes priority, re-reads status, keeps old value on failure, and rejects bad values', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const saved = structuredClone(output)
        saved.cells[0].primary.model = 'grocer-free'
        writeFileSync(join(folder, 'saving.json'), JSON.stringify(saved))
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1 $2" = "choices priority" ]; then`,
          `  [ -f "${folder}/fail" ] && exit 2`,
          `  printf '%s' "$3" > "${folder}/p"`,
          `  printf '{"schema":1,"action":"priority","file":"choices.json","priority":"%s"}' "$3"`,
          `elif [ "$1" = choices ]; then`,
          `  p=$(cat "${folder}/p" 2>/dev/null || echo balance)`,
          `  printf '{"schema":1,"action":"show","file":"choices.json","priority":"%s","pins":[],"avoid":[],"limits":[],"notes":[]}' "$p"`,
          'else',
          `  echo status >> "${folder}/runs"`,
          `  [ "$(cat "${folder}/p" 2>/dev/null)" = saving ] && cat "${folder}/saving.json" || cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        // Invalid value is rejected without running modelier.
        await assert.rejects(
          () => worker.request('priority.set', { priority: 'bogus' as Priority }),
          { code: 'invalid_params' }
        )
        assert.equal(existsSync(join(folder, 'runs')), false)

        // Failure keeps the old priority and does not re-read status.
        writeFileSync(join(folder, 'fail'), '')
        const failed = await worker.request('priority.set', { priority: 'saving' })
        assert.equal(failed.ok, false)
        assert.equal(failed.state.priority, 'balance')
        assert.equal(existsSync(join(folder, 'runs')), false)

        // Success updates priority and re-reads status.
        rmSync(join(folder, 'fail'))
        const before = worker.posts.length
        const changed = await worker.request('priority.set', { priority: 'saving' })
        assert.equal(changed.ok, true)
        assert.equal(changed.state.priority, 'saving')
        assert.equal(changed.state.loading, true)
        await posted(worker, before + 2)
        const state = await worker.request('status.get')
        assert.equal(state.priority, 'saving')
        assert.equal(state.data?.cells[0].primary?.model, 'grocer-free')
        assert.equal(state.loading, false)
      }
    )
  })

  void test('runs pin, avoid, limit and remove, re-reads choices and status, and rejects bad values', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(choicesOutput))
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1" = choices ] && [ $# -eq 2 ]; then cat "${folder}/choices.json"`,
          `elif [ "$1" = choices ]; then`,
          `  echo "$*" >> "${folder}/calls"`,
          `  [ -f "${folder}/fail" ] && exit 2`,
          `  printf '%s' '{"schema":1,"action":"ok"}'`,
          'else',
          `  echo status >> "${folder}/runs"`,
          `  cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        // Bad values never run modelier.
        const badCalls: Promise<unknown>[] = [
          worker.request('choices.pin', { route: 'unknown/route', tier: null }),
          worker.request('choices.pin', { route: 'bistro/petit', tier: 'frontier' }),
          worker.request('choices.avoid', { route: 'unknown/route', tier: 'standard' }),
          worker.request('choices.limit', { pool: 'unknown', window: 'weekly', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'balance', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: '5h', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 0 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 101 }),
          worker.request('choices.remove', { id: 'p1' })
        ]
        for (const call of badCalls) {
          await assert.rejects(() => call, { code: 'invalid_params' })
        }
        assert.equal(existsSync(join(folder, 'calls')), false)
        assert.equal(existsSync(join(folder, 'runs')), false)

        // Failed change keeps old data and does not re-read status.
        writeFileSync(join(folder, 'fail'), '')
        const failed = await worker.request('choices.pin', { route: 'bistro/petit', tier: 'standard' })
        assert.equal(failed.ok, false)
        assert.deepEqual(failed.state.choices?.pins, [])
        assert.equal(existsSync(join(folder, 'runs')), false)

        // Success runs the command, then re-reads choices and status.
        rmSync(join(folder, 'fail'))
        const updated = {
          ...choicesOutput,
          pins: [{ id: 'p1', route: 'bistro/petit', tiers: ['standard'] }]
        }
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(updated))

        let before = worker.posts.length
        const pinned = await worker.request('choices.pin', { route: 'bistro/petit', tier: 'standard' })
        assert.equal(pinned.ok, true)
        await posted(worker, before + 2)
        assert.equal((await worker.request('status.get')).choices?.pins[0].id, 'p1')

        before = worker.posts.length
        assert.equal((await worker.request('choices.avoid', { route: 'cafe/grand', tier: null })).ok, true)
        await posted(worker, before + 2)

        before = worker.posts.length
        assert.equal(
          (await worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 75 })).ok,
          true
        )
        await posted(worker, before + 2)

        writeFileSync(join(folder, 'choices.json'), JSON.stringify(choicesOutput))
        before = worker.posts.length
        assert.equal((await worker.request('choices.remove', { id: 'p1' })).ok, true)
        await posted(worker, before + 2)
        assert.deepEqual((await worker.request('status.get')).choices?.pins, [])

        assert.deepEqual(
          readFileSync(join(folder, 'calls'), 'utf8').trim().split('\n'),
          [
            'choices pin bistro/petit --tier standard --json',
            'choices pin bistro/petit --tier standard --json',
            'choices avoid --route cafe/grand --json',
            'choices limit bistro --window weekly --stop-at 75 --json',
            'choices remove p1 --json'
          ]
        )
      }
    )
  })

  void test('does not leave old models on screen when priority changes during a status read', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const saved = structuredClone(output)
        saved.cells[0].primary.model = 'grocer-free'
        writeFileSync(join(folder, 'saving.json'), JSON.stringify(saved))
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1 $2" = "choices priority" ]; then`,
          `  printf '%s' "$3" > "${folder}/p"`,
          `  printf '{"schema":1,"action":"priority","file":"choices.json","priority":"%s"}' "$3"`,
          `elif [ "$1" = choices ]; then`,
          `  p=$(cat "${folder}/p" 2>/dev/null || echo balance)`,
          `  printf '{"schema":1,"action":"show","file":"choices.json","priority":"%s","pins":[],"avoid":[],"limits":[],"notes":[]}' "$p"`,
          'else',
          `  : > "${folder}/started"`,
          `  while [ ! -e "${folder}/go" ]; do sleep 0.01; done`,
          `  [ "$(cat "${folder}/p" 2>/dev/null)" = saving ] && cat "${folder}/saving.json" || cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        const before = worker.posts.length
        await worker.request('status.read')
        await until(() => existsSync(join(folder, 'started')))

        const changed = await worker.request('priority.set', { priority: 'saving' })
        assert.equal(changed.ok, true)
        assert.equal(changed.state.loading, true)

        writeFileSync(join(folder, 'go'), '')
        await posted(worker, before + 2)
        const state = await worker.request('status.get')
        assert.equal(state.priority, 'saving')
        assert.equal(state.data?.cells[0].primary?.model, 'grocer-free')
        assert.equal(state.loading, false)
      }
    )
  })
}
