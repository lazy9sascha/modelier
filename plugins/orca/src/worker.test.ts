import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assert, mockHost, mountWorker, test, type TestWorker } from 'orca/testing'
import { choicesOutput, leaderOutput, output, scoresOutput } from './fixture.ts'
import { DOMAINS, MAX_MODEL_OPTIONS, TIERS, type Priority, type State } from './protocol.ts'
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
        assert.equal(state.choicesError, null)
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

  void test('reads choices, keeps last good choices on failure, and blocks changes until refreshed', async () => {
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
            pins: [{ id: 'p1', route: 'bistro/petit', tiers: ['standard'] }],
            limits: [{ id: 'l1', pool: 'bistro', window: 'weekly', stop_at: 80 }]
          })
        )
        await worker.request('status.read')
        await posted(worker, 6)
        const loaded = await worker.request('status.get')
        assert.equal(loaded.priority, 'saving')
        assert.equal(loaded.choices?.pins[0].id, 'p1')
        assert.equal(loaded.choicesError, null)

        // Failed choices read keeps last good choices and priority, and blocks all choice mutations.
        rmSync(join(folder, 'choices.json'))
        await worker.request('status.read')
        await posted(worker, 8)
        const state = await worker.request('status.get')
        assert.equal(state.priority, 'saving')
        assert.equal(state.choices?.pins[0].id, 'p1')
        assert.equal(state.choicesError?.kind, 'failed')
        assert.equal(state.data?.cells[0].primary?.model, 'bistro-petit')
        assert.equal(state.error, null)

        for (const blocked of [
          worker.request('choices.pin', { route: 'cafe/grand', tier: null }),
          worker.request('choices.avoid', { route: 'cafe/grand', tier: null }),
          worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 70 }),
          worker.request('choices.remove', {
            item: { id: 'p1', route: 'bistro/petit', tiers: ['standard'] }
          })
        ]) {
          await assert.rejects(() => blocked, { code: 'invalid_params' })
        }
      }
    )
  })

  void test('changes priority, refreshes in background on failure without waiting, and rejects mismatched results', async () => {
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
          `  [ -f "${folder}/wrong_reply" ] && { printf '{"schema":1,"action":"priority","priority":"balance"}'; exit 0; }`,
          `  p=$5`,
          `  printf '%s' "$p" > "${folder}/p"`,
          `  printf '{"schema":1,"action":"priority","file":"choices.json","priority":"%s"}' "$p"`,
          `elif [ "$1" = choices ]; then`,
          `  p=$(cat "${folder}/p" 2>/dev/null || echo balance)`,
          `  printf '{"schema":1,"action":"show","file":"choices.json","priority":"%s","pins":[],"avoid":[],"limits":[],"notes":[]}' "$p"`,
          'else',
          `  [ -f "${folder}/slow_status" ] && sleep 0.5`,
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

        // Mismatched priority response returns ok: false and triggers background read.
        let before = worker.posts.length
        writeFileSync(join(folder, 'wrong_reply'), '')
        const wrong = await worker.request('priority.set', { priority: 'saving' })
        assert.equal(wrong.ok, false)
        assert.equal(wrong.state.priority, 'balance')
        await posted(worker, before + 2)
        rmSync(join(folder, 'wrong_reply'))

        // Failure returns immediately without waiting for slow status read, then background read updates state.
        writeFileSync(join(folder, 'p'), 'performance')
        writeFileSync(join(folder, 'fail'), '')
        writeFileSync(join(folder, 'slow_status'), '')
        before = worker.posts.length
        const t0 = Date.now()
        const failed = await worker.request('priority.set', { priority: 'saving' })
        assert.ok(Date.now() - t0 < 400, 'did not wait for slow background read')
        assert.equal(failed.ok, false)
        assert.equal(failed.state.loading, true)
        await posted(worker, before + 2)
        assert.equal((await worker.request('status.get')).priority, 'performance')
        rmSync(join(folder, 'slow_status'))

        // Success updates priority and re-reads status.
        rmSync(join(folder, 'fail'))
        before = worker.posts.length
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

  void test('enforces preflight check on remove/limit, explicit all-scope pin guard, warnings, and 500-route cap', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const pinItem = {
          id: 'p1',
          route: 'bistro/petit',
          tiers: [...TIERS],
          domains: [...DOMAINS],
          effort: 'high',
          note: 'Keep'
        }
        const limit1 = { id: 'l1', pool: 'bistro', window: 'weekly', stop_at: 80, note: 'Keep 20%' }
        writeFileSync(
          join(folder, 'choices.json'),
          JSON.stringify({ ...choicesOutput, pins: [pinItem], limits: [limit1] })
        )
        await worker.request('status.read')
        await posted(worker, 4)

        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1" = choices ] && [ $# -eq 2 ]; then cat "${folder}/choices.json"`,
          `elif [ "$1" = choices ]; then`,
          `  echo "$*" >> "${folder}/calls"`,
          `  [ -f "${folder}/fail" ] && exit 2`,
          `  [ -f "${folder}/show_reply" ] && { cat "${folder}/choices.json"; exit 0; }`,
          `  sub=$2`,
          `  list=pins`,
          `  action=added`,
          `  warnings='[]'`,
          `  if [ "$sub" = avoid ]; then list=avoid; warnings='["no leader is left"]'; fi`,
          `  if [ "$sub" = limit ]; then list=limits; action=replaced; fi`,
          `  if [ "$sub" = remove ]; then list=pins; action=removed; fi`,
          `  printf '{"schema":1,"action":"%s","list":"%s","warnings":%s}' "$action" "$list" "$warnings"`,
          'else',
          `  echo status >> "${folder}/runs"`,
          `  cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        // Bad values, explicit all-11-domains/4-tiers duplicate pin, and mismatched item never run CLI.
        const badCalls: Promise<unknown>[] = [
          worker.request('choices.pin', { route: 'unknown/route', tier: null }),
          worker.request('choices.pin', { route: 'bistro/petit', tier: 'frontier' }),
          worker.request('choices.pin', { route: 'bistro/petit', tier: null }), // matches explicit all-tiers/all-domains pin!
          worker.request('choices.avoid', { route: 'unknown/route', tier: 'standard' }),
          worker.request('choices.limit', { pool: 'unknown', window: 'weekly', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'balance', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: '5h', stopAt: 80 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 0 }),
          worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 101 }),
          worker.request('choices.remove', { item: { id: 'p1', route: 'cafe/grand' } })
        ]
        for (const call of badCalls) {
          await assert.rejects(() => call, { code: 'invalid_params' })
        }
        assert.equal(existsSync(join(folder, 'calls')), false)
        assert.equal(existsSync(join(folder, 'runs')), false)

        // Preflight aborts remove when item changed externally on disk right before removal.
        const updatedPin = { id: 'p1', route: 'cafe/grand', tiers: ['standard'] }
        writeFileSync(
          join(folder, 'choices.json'),
          JSON.stringify({ ...choicesOutput, pins: [updatedPin], limits: [limit1] })
        )
        const abortedRemove = await worker.request('choices.remove', { item: pinItem })
        assert.equal(abortedRemove.ok, false)
        assert.equal(abortedRemove.state.choices?.pins[0].route, 'cafe/grand')
        assert.equal(existsSync(join(folder, 'calls')), false)

        // Preflight aborts limit when existing limit changed externally on disk right before replace.
        const changedLimit = { ...limit1, note: 'New external note' }
        writeFileSync(
          join(folder, 'choices.json'),
          JSON.stringify({ ...choicesOutput, pins: [updatedPin], limits: [changedLimit] })
        )
        const abortedLimit = await worker.request('choices.limit', {
          pool: 'bistro',
          window: 'weekly',
          stopAt: 75
        })
        assert.equal(abortedLimit.ok, false)
        assert.equal(abortedLimit.state.choices?.limits[0].note, 'New external note')
        assert.equal(existsSync(join(folder, 'calls')), false)

        // Failed change triggers background read without waiting.
        writeFileSync(join(folder, 'fail'), '')
        let before = worker.posts.length
        const failed = await worker.request('choices.pin', { route: 'cafe/grand', tier: null })
        assert.equal(failed.ok, false)
        await posted(worker, before + 2)
        rmSync(join(folder, 'fail'))

        // Show response to avoid is rejected as bad_data -> ok: false.
        writeFileSync(join(folder, 'show_reply'), '')
        before = worker.posts.length
        const bogusAction = await worker.request('choices.avoid', { route: 'cafe/grand', tier: null })
        assert.equal(bogusAction.ok, false)
        await posted(worker, before + 2)
        rmSync(join(folder, 'show_reply'))

        // Replacing matching limit passes preflight and preserves existing limit's note via --note=VALUE.
        before = worker.posts.length
        const limited = await worker.request('choices.limit', {
          pool: 'bistro',
          window: 'weekly',
          stopAt: 75
        })
        assert.equal(limited.ok, true)
        await posted(worker, before + 2)

        // Avoid records warnings until next change.
        before = worker.posts.length
        const avoided = await worker.request('choices.avoid', { route: 'cafe/grand', tier: null })
        assert.equal(avoided.ok, true)
        assert.deepEqual(avoided.state.choiceWarnings, ['no leader is left'])
        await posted(worker, before + 2)
        assert.deepEqual((await worker.request('status.get')).choiceWarnings, ['no leader is left'])

        // Remove passes preflight with matching full item and clears old warnings.
        before = worker.posts.length
        const removed = await worker.request('choices.remove', { item: updatedPin })
        assert.equal(removed.ok, true)
        assert.deepEqual(removed.state.choiceWarnings, [])
        await posted(worker, before + 2)

        // Multiple limits for same pool and window are refused.
        writeFileSync(
          join(folder, 'choices.json'),
          JSON.stringify({
            ...choicesOutput,
            limits: [limit1, { id: 'l2', pool: 'bistro', window: 'weekly', stop_at: 70 }]
          })
        )
        await worker.request('status.read')
        await posted(worker, worker.posts.length + 2)
        await assert.rejects(
          () => worker.request('choices.limit', { pool: 'bistro', window: 'weekly', stopAt: 65 }),
          { code: 'invalid_params' }
        )

        assert.deepEqual(
          readFileSync(join(folder, 'calls'), 'utf8').trim().split('\n'),
          [
            'choices pin --json -- cafe/grand',
            'choices avoid --route=cafe/grand --json',
            'choices limit --window=weekly --stop-at 75 --note=New external note --json -- bistro',
            'choices avoid --route=cafe/grand --json',
            'choices remove --json -- p1'
          ]
        )
      }
    )
  })

  void test('drops choices with TOO_MUCH when new status and old choices together exceed 1 MiB', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const note500 = '한'.repeat(500)
        const hugeChoices = {
          ...choicesOutput,
          pins: numbered(50, (i) => ({ id: `p${i}`, route: 'bistro/petit', note: note500 })),
          avoid: numbered(50, (i) => ({ id: `a${i}`, route: 'bistro/petit', note: note500 })),
          limits: numbered(50, (i) => ({
            id: `l${i}`,
            pool: 'bistro',
            window: 'weekly',
            stop_at: 80,
            note: note500
          })),
          notes: numbered(50, (i) => ({ id: `n${i}`, text: note500 }))
        }
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(hugeChoices))
        await worker.request('status.read')
        await posted(worker, 4)
        assert.equal((await worker.request('status.get')).choices?.pins.length, 50)

        // New status ~800 KB fits alone, but combined with the 300 KB choices it exceeds 1 MiB.
        const bigStatus = outputOf(820_000)
        writeFileSync(join(folder, 'status.json'), bigStatus)
        rmSync(join(folder, 'choices.json')) // failed choices read would otherwise keep old choices!
        await worker.request('status.read')
        await posted(worker, 6)
        const state = await worker.request('status.get')
        assert.ok(counted(state) <= 1024 * 1024, `state exceeded 1 MiB: ${counted(state)}`)
        assert.equal(state.choices, null)
        assert.equal(state.choicesError?.cause, 'too_much')
        assert.ok(state.data)
      }
    )
  })

  void test('rejects a 501st route that is outside the 500-route Select list', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const base = structuredClone(output)
        const cells = Array.from({ length: 11 }, (_, c) => ({
          ...base.cells[0],
          domain: `d${c}`,
          primary: null,
          alternatives: [],
          rejected: Array.from({ length: 50 }, (_, r) => ({
            route: `r-${c}-${r}`,
            agent: 'bistro-cli',
            model: `m-${c}-${r}`,
            reason: 'pool_RED'
          }))
        }))
        writeFileSync(join(folder, 'status.json'), JSON.stringify({ ...base, cells }))
        await worker.request('status.read')
        await posted(worker, 4)

        // First route works, 501st route (past MAX_MODEL_OPTIONS=500) is rejected.
        assert.equal(MAX_MODEL_OPTIONS, 500)
        await assert.rejects(
          () => worker.request('choices.pin', { route: 'r-10-0', tier: 'standard' }),
          { code: 'invalid_params' }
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
          `  p=$5`,
          `  printf '%s' "$p" > "${folder}/p"`,
          `  printf '{"schema":1,"action":"priority","file":"choices.json","priority":"%s"}' "$p"`,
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

  void test('returns updated choices from 1s re-read after choices.pin while status still runs, and keeps present behavior if quick read fails', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(choicesOutput))
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1" = choices ] && [ $# -eq 2 ]; then`,
          `  [ -f "${folder}/slow_choices" ] && sleep 1.3`,
          `  cat "${folder}/choices.json"`,
          `elif [ "$1 $2" = "choices pin" ]; then`,
          `  printf '%s' '{"schema":1,"action":"show","priority":"balance","pins":[{"id":"p1","route":"bistro/petit","tiers":["standard"]}],"avoid":[],"limits":[],"notes":[]}' > "${folder}/choices.json"`,
          `  printf '{"schema":1,"action":"added","list":"pins","warnings":[]}'`,
          'else',
          `  [ -f "${folder}/slow_status" ] && { : > "${folder}/status_started"; while [ ! -e "${folder}/go" ]; do sleep 0.01; done; }`,
          `  cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        // Pin succeeds while slow status command still runs; answer already includes the new pin.
        writeFileSync(join(folder, 'slow_status'), '')
        const before = worker.posts.length
        const pinned = await worker.request('choices.pin', {
          route: 'bistro/petit',
          tier: 'standard'
        })
        await until(() => existsSync(join(folder, 'status_started')))
        assert.equal(pinned.ok, true)
        assert.equal(pinned.state.loading, true)
        assert.equal(pinned.state.choicesError, null)
        assert.equal(pinned.state.choices?.pins[0].id, 'p1')

        writeFileSync(join(folder, 'go'), '')
        await posted(worker, before + 2)
        rmSync(join(folder, 'slow_status'))
        rmSync(join(folder, 'go'))

        // When quick 1s re-read times out, change still succeeds without setting choicesError.
        writeFileSync(join(folder, 'choices.json'), JSON.stringify(choicesOutput))
        await worker.request('status.read')
        await posted(worker, worker.posts.length + 2)
        writeFileSync(join(folder, 'slow_choices'), '')
        const beforeSlow = worker.posts.length
        const pinnedSlow = await worker.request('choices.pin', {
          route: 'bistro/petit',
          tier: 'standard'
        })
        assert.equal(pinnedSlow.ok, true)
        assert.equal(pinnedSlow.state.choicesError, null)
        assert.deepEqual(pinnedSlow.state.choices?.pins, [])
        rmSync(join(folder, 'slow_choices'))
        await posted(worker, beforeSlow + 2)
        assert.equal((await worker.request('status.get')).choices?.pins[0].id, 'p1')
      }
    )
  })

  void test('does not read scores on start, caches score reads for 1 hour, and supports exit 3 and force retry', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        writeFileSync(join(folder, 'scores.json'), JSON.stringify(scoresOutput))
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1" = choices ]; then cat "${folder}/choices.json"`,
          `elif [ "$1" = score ]; then`,
          `  echo score >> "${folder}/score.runs"`,
          `  [ -f "${folder}/score_fail" ] && exit 2`,
          `  [ -f "${folder}/score_old" ] && { echo "modelier: error: the following arguments are required: --models" >&2; exit 2; }`,
          `  cat "${folder}/scores.json"`,
          `  [ -f "${folder}/score_exit3" ] && exit 3`,
          `  exit 0`,
          'else',
          `  cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        // Start read and explicit status.read never trigger score.
        await worker.request('status.read')
        await posted(worker, 4)
        assert.equal(existsSync(join(folder, 'score.runs')), false)
        assert.equal((await worker.request('scores.get')).data, null)

        // First scores.read starts the score command and posts scores.changed.
        const initial = await worker.request('scores.read')
        assert.equal(initial.loading, true)
        await until(() => worker.posts.some((p) => p.event === 'scores.changed'))
        const loaded = await worker.request('scores.get')
        assert.equal(loaded.loading, false)
        assert.equal(loaded.error, null)
        assert.equal(loaded.data?.models.length, 3)
        assert.equal(readFileSync(join(folder, 'score.runs'), 'utf8'), 'score\n')

        // Second scores.read within 1 hour uses the in-memory cache without spawning modelier.
        const cached = await worker.request('scores.read')
        assert.equal(cached.loading, false)
        assert.equal(cached.data?.models.length, 3)
        assert.equal(readFileSync(join(folder, 'score.runs'), 'utf8'), 'score\n')

        // force: true re-reads, and exit 3 with valid JSON is a normal result.
        writeFileSync(join(folder, 'score_exit3'), '')
        const forced = await worker.request('scores.read', { force: true })
        assert.equal(forced.loading, true)
        await until(() => readFileSync(join(folder, 'score.runs'), 'utf8') === 'score\nscore\n')
        await until(() => (worker.posts.filter((p) => p.event === 'scores.changed').length) >= 2)
        const afterExit3 = await worker.request('scores.get')
        assert.equal(afterExit3.error, null)
        assert.equal(afterExit3.data?.models.length, 3)
        rmSync(join(folder, 'score_exit3'))

        // Older modelier needing --models sets cause: 'needs_models'.
        writeFileSync(join(folder, 'score_old'), '')
        await worker.request('scores.read', { force: true })
        await until(() => (worker.posts.filter((p) => p.event === 'scores.changed').length) >= 3)
        const older = await worker.request('scores.get')
        assert.equal(older.error?.cause, 'needs_models')
      }
    )
  })

  void test('does not let a slow score read block status, leaders or choices', async () => {
    await run(
      (folder) => `cat "${folder}/status.json"`,
      async (worker, folder) => {
        await posted(worker, 2)
        const script = [
          '#!/bin/sh',
          `if [ "$1" = leader ]; then cat "${folder}/leader.json"`,
          `elif [ "$1" = choices ]; then cat "${folder}/choices.json"`,
          `elif [ "$1" = score ]; then`,
          `  echo $$ > "${folder}/score.pid"`,
          `  while [ ! -e "${folder}/score_go" ]; do sleep 0.02; done`,
          `  cat "${folder}/scores.json"`,
          'else',
          `  cat "${folder}/status.json"`,
          'fi'
        ]
        writeFileSync(join(folder, 'scores.json'), JSON.stringify(scoresOutput))
        writeFileSync(join(folder, 'modelier'), script.join('\n'))

        await worker.request('scores.read')
        await until(() => existsSync(join(folder, 'score.pid')))
        const before = worker.posts.length
        await worker.request('status.read')
        await posted(worker, before + 2)
        assert.equal((await worker.request('status.get')).loading, false)
        assert.equal((await worker.request('scores.get')).loading, true)

        const pid = Number(readFileSync(join(folder, 'score.pid'), 'utf8'))
        await worker.deactivate()
        await gone(pid)
      }
    )
  })
}
