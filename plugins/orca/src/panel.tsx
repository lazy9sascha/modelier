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
  Table,
  Text,
  type PanelContext,
  type TableRow
} from 'orca'
import type { Cell, ReadError, Route, State, Status } from './protocol.ts'

const state = atom<State | null>(null)
/** The message of a request to the worker that failed. */
const lost = atom(false)
const selected = atom<string | null>(null)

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
    const base = { pool: pool.pool, grade: pool.grade }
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

/** The rejection reasons of the contract, in plain English. An unknown one shows as it is. */
function why(reason: string): string {
  const after = (prefix: string) => reason.slice(prefix.length)
  if (reason === 'pool_RED') return 'The pool is RED.'
  if (reason === 'pool_UNKNOWN') return 'The pool is UNKNOWN.'
  if (reason === 'excluded_vendor') return 'The vendor is excluded.'
  if (reason === 'overflow_not_permitted') return 'Paid extra use is not permitted.'
  if (reason.startsWith('vetoed_by_')) return `Pool ${after('vetoed_by_')} blocks it.`
  if (reason.startsWith('limited_by_')) return `Pool ${after('limited_by_')} limits it.`
  return reason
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
          {cell.rejected.map((route) => (
            <ListItem title={route.model} description={`${route.route} · ${why(route.reason)}`} />
          ))}
        </List>
      )}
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
  const loading = current === null || current.loading
  const chosen = data?.cells.find((cell) => cellKey(cell) === read(selected))

  return (
    <Stack gap="md">
      <Row justify="between" align="center" gap="sm" wrap>
        {loading ? (
          <Text muted size="sm">
            Reading…
          </Text>
        ) : current?.readAt ? (
          <Text muted size="sm">
            {current.error ? 'Old data, read ' : 'Read '}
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
          disabled={current?.loading === true}
          onPress={() => ask('status.read')}
        >
          Read again
        </Button>
      </Row>

      {read(lost) && (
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
                {problem.name}: {problem.reason}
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
              rows={poolRows(data)}
              emptyText="No pools."
            />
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
              rows={cellRows(data)}
              selectionMode="single"
              selected={chosen ? [cellKey(chosen)] : []}
              onSelectionChange={({ keys }) => set(selected, keys[0] ?? null)}
              emptyText="No tasks."
            />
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
