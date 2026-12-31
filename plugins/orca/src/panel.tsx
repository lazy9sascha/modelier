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
  RadioGroup,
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
import { problemText, why } from './words.ts'

const state = atom<State | null>(null)
/** The message of a request to the worker that failed. */
const lost = atom(false)
/** The key of a cell, not of a row: a new read can move the cell to a different row. */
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
const domainName = (cell: Cell): string => (cell.domain === '*' ? 'other' : cell.domain)

/** The cells of one row: one tier, one primary route and one effort. `cells` is never empty. */
type Group = { key: string; cells: Cell[] }

function group(cells: Cell[]): Group[] {
  const members = new Map<string, Cell[]>()
  for (const cell of cells) {
    // Without quota data in the key, a selected row stays selected when only the quota changes.
    const key = JSON.stringify([cell.tier, cell.primary?.route, cell.primary?.effort])
    const found = members.get(key)
    if (found) found.push(cell)
    else members.set(key, [cell])
  }
  return [...members].map(([key, found]) => ({
    key,
    // `other` goes last. The sort keeps the order of the other domains.
    cells: found.sort((a, b) => Number(a.domain === '*') - Number(b.domain === '*'))
  }))
}

function poolRows(data: Status): TableRow[] {
  return data.pools.flatMap((pool) => {
    const grade = pool.expiring ? `${pool.grade} expiring` : pool.grade
    const base = { pool: pool.pool, grade }
    if (pool.windows.length === 0) {
      const use = pool.unmetered ? 'unmetered' : '—'
      // A pool can have the name `bistro/weekly`. A window never has an empty name or a slash.
      return [{ key: `${pool.pool}/`, cells: { ...base, use, reset: '—' } }]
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

/** A narrow column cuts the end of a name, so `free` goes first. */
function shortName(model: string): string {
  // The provider prefix would hide the name in a narrow side bar. The details show it.
  return model.slice(model.lastIndexOf('/') + 1).replace(/^(.+)[-:]free$/, 'free · $1')
}

function taskRows(groups: Group[]): TableRow[] {
  return groups.map(({ key, cells }) => {
    const [first] = cells
    const names = cells.map(domainName)
    return {
      key,
      cells: {
        tier: first.tier,
        domains: names.length > 2 ? `${names[0]} +${names.length - 1}` : names.join(', '),
        model: first.primary ? shortName(first.primary.model) : 'no route',
        effort: first.primary?.effort ?? '—'
      }
    }
  })
}

function describe(route: Route): string {
  const effort = route.effort ? `effort ${route.effort} · ` : ''
  return `${route.route} · ${effort}${route.grade} · ${route.reason}`
}

/** `cell` is the cell of `cells` whose routes show. */
function Details({ cell, cells }: { cell: Cell; cells: Cell[] }) {
  return (
    <Stack gap="sm">
      <Heading level={3}>
        {cell.tier}/{domainName(cell)}
      </Heading>
      {cells.length > 1 && (
        <RadioGroup
          label="Domain"
          orientation="horizontal"
          value={cellKey(cell)}
          options={cells.map((each) => ({ value: cellKey(each), label: domainName(each) }))}
          onChange={(value) => set(selected, value)}
        />
      )}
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
  // A worker that did not answer ends the wait, so that the button works again.
  const failed = read(lost)
  const loading = !failed && (current?.loading ?? true)
  const groups = group(data?.cells ?? [])
  const chosen = data?.cells.find((cell) => cellKey(cell) === read(selected))
  const row = chosen && groups.find((each) => each.cells.includes(chosen))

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
                { key: 'pool', label: 'Name', minWidth: 'sm' },
                { key: 'grade', label: 'Grade', width: 'xs' },
                { key: 'use', label: 'Use', width: 'sm' },
                { key: 'reset', label: 'Reset', width: 'xs', hideBelow: 'sm' }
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
                { key: 'tier', label: 'Tier', width: 'xs' },
                { key: 'domains', label: 'Domains', minWidth: 'sm' },
                { key: 'model', label: 'Model', minWidth: 'md' },
                { key: 'effort', label: 'Effort', width: 'xs', hideBelow: 'sm' }
              ]}
              rows={taskRows(groups)}
              selectionMode="single"
              selected={row ? [row.key] : []}
              onSelectionChange={({ keys }) => {
                const next = groups.find((each) => each.key === keys[0])
                set(selected, next ? cellKey(next.cells[0]) : null)
              }}
              emptyText="No tasks."
            />
          </Stack>
          {row ? (
            <Details cell={chosen} cells={row.cells} />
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
