// The panel shows the last read. State is in memory only.
import {
  atom,
  Box,
  Button,
  Callout,
  Code,
  EmptyState,
  Heading,
  List,
  ListItem,
  plugin,
  read,
  RelativeTime,
  Row,
  set,
  Stack,
  update,
  Table,
  Text,
  type Atom,
  type PanelContext,
  type TableRow
} from 'orca'
import type { Cell, ReadError, Route, State, Status } from './protocol.ts'
import { problemText, why } from './words.ts'

const state = atom<State | null>(null)
/** The message of a request to the worker that failed. */
const lost = atom(false)
const selected = atom<string | null>(null)

const PAGE = 50
/** Orca refuses a very large drawing, so past this number the first rows go away. */
const MOST = 500
const shownPools = atom(PAGE)
const shownCells = atom(PAGE)
const shownRejected = atom(PAGE)

/** The rows up to `shown`. A list can become shorter after `shown` was set. */
function onPage<T>(rows: readonly T[], shown: number): T[] {
  const end = Math.min(shown, rows.length)
  return rows.slice(Math.max(0, end - MOST), end)
}

function More({ what, total, shown }: { what: string; total: number; shown: Atom<number> }) {
  const count = read(shown)
  if (total <= PAGE) return null
  return (
    <Row gap="xs" wrap>
      {count < total && (
        <Button size="sm" variant="ghost" onPress={() => update(shown, (n) => n + PAGE)}>
          Show 50 more {what}
        </Button>
      )}
      {Math.min(count, total) > MOST && (
        <Button
          size="sm"
          variant="ghost"
          onPress={() => update(shown, (n) => Math.min(n, total) - PAGE)}
        >
          Show earlier {what}
        </Button>
      )}
    </Row>
  )
}

function select(key: string | null): void {
  set(selected, key)
  set(shownRejected, PAGE)
}

async function ask(name: 'status.get' | 'status.read'): Promise<void> {
  try {
    set(state, await plugin.request(name))
    set(lost, false)
  } catch {
    set(lost, true)
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('status.changed', () => void ask('status.get')))
  void ask('status.get')
}

const cellKey = (cell: Cell): string => `${cell.tier}/${cell.domain}`

function poolRows(data: Status): TableRow[] {
  return data.pools.flatMap((pool) => {
    const grade = pool.expiring ? `${pool.grade} expiring` : pool.grade
    const base = { pool: pool.pool, grade }
    if (pool.windows.length === 0) {
      const use = pool.unmetered ? 'unmetered' : '—'
      return [{ key: pool.pool, cells: { ...base, use, reset: '—' } }]
    }
    return pool.windows.map((window) => ({
      key: `${pool.pool}/${window.window}`,
      cells: {
        ...base,
        use: `${window.usedPct === null ? '?' : `${Math.round(window.usedPct)}%`} ${window.window}`,
        reset:
          window.resetsAt === null
            ? '—'
            : ({ type: 'relative', at: window.resetsAt, format: 'short' } as const)
      }
    }))
  })
}

function cellRows(data: Status): TableRow[] {
  return data.cells.map((cell) => ({
    key: cellKey(cell),
    cells: {
      task: cellKey(cell),
      model: cell.primary?.model ?? 'no route',
      effort: cell.primary?.effort ?? '—',
      reason: cell.primary?.reason ?? 'Select to see why'
    }
  }))
}

function describe(route: Route): string {
  const effort = route.effort ? `effort ${route.effort} · ` : ''
  return `${route.route} · ${effort}${route.grade} · ${route.reason}`
}

function Details({ cell }: { cell: Cell }) {
  return (
    <Stack gap="sm">
      <Heading level={3}>{cellKey(cell)}</Heading>
      {cell.warnings.map((warning) => (
        <Text tone="warning" size="sm">
          {warning}
        </Text>
      ))}
      {cell.primary ? (
        <List label="Selected">
          <ListItem title={cell.primary.model} description={describe(cell.primary)} />
        </List>
      ) : (
        <Text tone="warning" size="sm">
          No route is available.
        </Text>
      )}
      <Text weight="semibold" size="sm">
        Alternatives
      </Text>
      {cell.alternatives.length === 0 ? (
        <Text muted size="sm">
          None.
        </Text>
      ) : (
        <List label="Alternatives">
          {cell.alternatives.map((route) => (
            <ListItem title={route.model} description={describe(route)} />
          ))}
        </List>
      )}
      <Text weight="semibold" size="sm">
        Rejected
      </Text>
      {cell.rejected.length === 0 ? (
        <Text muted size="sm">
          None.
        </Text>
      ) : (
        <List label="Rejected">
          {onPage(cell.rejected, read(shownRejected)).map((route) => (
            <ListItem title={route.model} description={`${route.route} · ${why(route.reason)}`} />
          ))}
        </List>
      )}
      <More what="rejected routes" total={cell.rejected.length} shown={shownRejected} />
    </Stack>
  )
}

function Failure({ error }: { error: ReadError }) {
  return (
    <Callout tone="warning" title="Read failed">
      <Stack gap="xs">
        <Text size="sm">{error.message}</Text>
        {error.kind === 'not_found' && (
          <Stack gap="xs">
            <Text size="sm">To install it, run this in a copy of the modelier repository:</Text>
            <Code block>pip install .</Code>
            <Text size="sm">
              Orca can have a shorter PATH than your terminal. To find the full path, run:
            </Text>
            <Code block>command -v modelier</Code>
          </Stack>
        )}
        {(error.kind === 'not_found' || error.kind === 'not_runnable') && (
          <Text size="sm">Put the full path in this plugin's setting "modelier command".</Text>
        )}
        {error.kind === 'failed' && (
          <Text size="sm">To see the cause, run "modelier status" in a terminal.</Text>
        )}
      </Stack>
    </Callout>
  )
}

export default function Panel() {
  const current = read(state)
  const data = current?.data ?? null
  // A worker that did not answer ends the wait, so that the button works again.
  const failed = read(lost)
  const loading = !failed && (current?.loading ?? true)
  const chosen = data?.cells.find((cell) => cellKey(cell) === read(selected))
  const pools = data ? poolRows(data) : []
  const cells = data ? cellRows(data) : []
  const visible = onPage(cells, read(shownCells))

  return (
    <Stack gap="md">
      <Row justify="between" align="center" gap="sm" wrap>
        {loading ? (
          <Text muted size="sm">
            Reading…
          </Text>
        ) : current?.readAt ? (
          <Text muted size="sm">
            {failed || current.error ? 'Old data, read ' : 'Read '}
            <RelativeTime at={current.readAt} />
          </Text>
        ) : (
          <Text muted size="sm">
            No data.
          </Text>
        )}
        <Button
          size="sm"
          variant="outline"
          icon="refresh"
          disabled={loading}
          onPress={() => ask('status.read')}
        >
          Read again
        </Button>
      </Row>

      {failed && (
        <Callout tone="warning" title="The plugin worker did not answer">
          <Text size="sm">Press "Read again".</Text>
        </Callout>
      )}
      {current?.error && <Failure error={current.error} />}
      {data && data.problems.length > 0 && (
        <Callout tone="warning" title="Usage problems">
          <Box direction="column" gap="xs">
            {data.problems.map((problem) => (
              <Text size="sm">
                {problem.name}: {problemText(problem.reason)}
              </Text>
            ))}
          </Box>
        </Callout>
      )}

      {data && (
        <Stack gap="md">
          <Stack gap="xs">
            <Heading level={2}>Pools</Heading>
            <Table
              label="Pools"
              columns={[
                { key: 'pool', label: 'Name', minWidth: 'xs' },
                { key: 'grade', label: 'Grade' },
                { key: 'use', label: 'Use' },
                { key: 'reset', label: 'Reset' }
              ]}
              rows={onPage(pools, read(shownPools))}
              emptyText="No pools."
            />
            <More what="pool rows" total={pools.length} shown={shownPools} />
          </Stack>
          <Stack gap="xs">
            <Heading level={2}>Tasks</Heading>
            <Table
              label="Tasks"
              columns={[
                { key: 'task', label: 'Task', minWidth: 'xs' },
                { key: 'model', label: 'Model', minWidth: 'xs' },
                { key: 'effort', label: 'Effort' },
                { key: 'reason', label: 'Reason' }
              ]}
              rows={visible}
              selectionMode="single"
              selected={visible.some((row) => row.key === read(selected)) ? [read(selected)!] : []}
              onSelectionChange={({ keys }) => select(keys[0] ?? null)}
              emptyText="No tasks."
            />
            <More what="tasks" total={cells.length} shown={shownCells} />
          </Stack>
          {chosen ? (
            <Details cell={chosen} />
          ) : (
            <Text muted size="sm">
              Select a task to see its other routes.
            </Text>
          )}
        </Stack>
      )}

      {!data && !loading && !current?.error && <EmptyState title="No data yet" icon="gauge" />}
    </Stack>
  )
}
