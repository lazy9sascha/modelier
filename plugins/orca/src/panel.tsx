// The panel shows the last read. State is in memory only.
import {
  atom,
  Badge,
  Box,
  Button,
  Callout,
  Card,
  Code,
  Collapsible,
  EmptyState,
  env,
  Heading,
  List,
  ListItem,
  plugin,
  Progress,
  RadioGroup,
  read,
  RelativeTime,
  Row,
  set,
  Stack,
  Tab,
  Tabs,
  Text,
  type PanelContext,
  type Tone
} from 'orca'
import { fullName, modelNames, poolName, poolNames, reasonText, type Model } from './names.ts'
import { PRIORITIES, type Cell, type Leader, type Pool, type Priority, type ReadError } from './protocol.ts'
import type { Route, State, Status, Window } from './protocol.ts'
import { gradeText, problemText, tierText, windowText, words, type Words } from './words.ts'

const state = atom<State | null>(null)
/** The message of a request to the worker that failed. */
const lost = atom(false)
/** Panel state, so that a new callout above the tabs cannot move the person to the first tab. */
const tab = atom('models')
/** The tier with open details. Only one opens, so that all data stays below the limits of Orca. */
const opened = atom<string | null>(null)
/** The key of a cell, not of a group: a new read can move the cell to a different group. */
const selected = atom<string | null>(null)
const changing = atom(false)
const priorityError = atom(false)

async function ask(name: 'status.get' | 'status.read'): Promise<void> {
  if (name === 'status.read') set(priorityError, false)
  try {
    set(state, await plugin.request(name))
    set(lost, false)
  } catch {
    set(lost, true)
  }
}

async function choose(value: string): Promise<void> {
  if (value === read(state)?.priority) return
  set(changing, true)
  set(priorityError, false)
  try {
    const result = await plugin.request('priority.set', { priority: value as Priority })
    set(state, result.state)
    set(lost, false)
    set(priorityError, !result.ok)
  } catch {
    set(lost, true)
  } finally {
    set(changing, false)
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('status.changed', () => void ask('status.get')))
  void ask('status.get')
}

const cellKey = (cell: Cell): string => `${cell.tier}/${cell.domain}`
const domainName = (t: Words, cell: Cell): string => (cell.domain === '*' ? t.other : cell.domain)

/** The cells of one tier, one primary route and one effort. `cells` is never empty. */
type Group = { key: string; cells: Cell[] }

function group(cells: Cell[]): Group[] {
  const members = new Map<string, Cell[]>()
  for (const cell of cells) {
    // Without quota data in the key, a group stays the same when only the quota changes.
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

const TIERS = ['frontier', 'standard', 'fast', 'trivial']

/** Only the tiers with cells. A tier that the plugin does not know goes after the four. */
function tiers(cells: Cell[]): [string, Cell[]][] {
  const found = new Map<string, Cell[]>(TIERS.map((tier) => [tier, []]))
  for (const cell of cells) {
    const members = found.get(cell.tier)
    if (members) members.push(cell)
    else found.set(cell.tier, [cell])
  }
  return [...found].filter(([, members]) => members.length > 0)
}

type Subscription = (pool: string) => string

function subscriptions(pools: Pool[]): Subscription {
  const label = poolNames(pools.map((pool) => pool.pool))
  const plans = new Map(pools.map(({ pool, plan }) => [pool, plan]))
  return (id) => {
    const name = label(id)
    const plan = plans.get(id)
    if (!plan || (' ' + name.toLowerCase()).endsWith(' ' + plan.toLowerCase())) return name
    return `${name} · ${plan[0].toUpperCase()}${plan.slice(1)}`
  }
}

type Names = (model: Model) => string

function names(t: Words, data: Status, leaders: Leader[]): Names {
  const routes = data.cells.flatMap((cell) => [
    ...(cell.primary ? [cell.primary] : []),
    ...cell.alternatives,
    ...cell.rejected
  ])
  return modelNames([...routes, ...leaders], t.free)
}

const TONES: Record<string, Tone> = {
  GREEN: 'success',
  AMBER: 'warning',
  RED: 'danger',
  DEGRADED: 'warning',
  UNKNOWN: 'neutral'
}

function Grade({ t, grade, text }: { t: Words; grade: string; text?: string }) {
  return <Badge tone={TONES[grade]}>{text ?? gradeText(t, grade)}</Badge>
}

/** A model, its effort and its grade. */
function Chosen({
  t,
  name,
  route
}: {
  t: Words
  name: Names
  route: Model & { effort: string | null; grade: string }
}) {
  return (
    <Row gap="sm" align="center" wrap>
      <Text weight="semibold">{name(route)}</Text>
      <Grade t={t} grade={route.grade} />
      {route.effort && (
        <Text muted size="sm">
          {`${t.effort}${route.effort}`}
        </Text>
      )}
    </Row>
  )
}

function LeaderCard({
  t,
  name,
  leaders,
  subscription
}: {
  t: Words
  name: Names
  leaders: Leader[]
  subscription: Subscription
}) {
  const [first, next] = leaders
  return (
    <Card title={t.leader}>
      {first ? (
        <Stack gap="xs">
          <Chosen t={t} name={name} route={first} />
          <Text muted size="sm">{subscription(first.pool)}</Text>
          {next && <Text size="sm">{`${t.nextLeader}${name(next)}`}</Text>}
        </Stack>
      ) : (
        <Text tone="warning" size="sm">
          {t.noLeader}
        </Text>
      )}
    </Card>
  )
}

function describe(t: Words, route: Route): string {
  const effort = route.effort ? `${t.effort}${route.effort} · ` : ''
  return `${route.route} · ${effort}${gradeText(t, route.grade)} · ${reasonText(route.reason)}`
}

/** All that modelier said about one cell. */
function CellDetails({ t, cell }: { t: Words; cell: Cell }) {
  return (
    <Stack gap="sm">
      {cell.warnings.map((warning) => (
        <Text tone="warning" size="sm">
          {warning}
        </Text>
      ))}
      {cell.primary ? (
        <List label={t.selected}>
          <ListItem title={fullName(cell.primary)} description={describe(t, cell.primary)} />
        </List>
      ) : (
        <Text tone="warning" size="sm">
          {t.noRoute}
        </Text>
      )}
      <Text weight="semibold" size="sm">
        {t.alternatives}
      </Text>
      {cell.alternatives.length === 0 ? (
        <Text muted size="sm">
          {t.none}
        </Text>
      ) : (
        <List label={t.alternatives}>
          {cell.alternatives.map((route) => (
            <ListItem title={fullName(route)} description={describe(t, route)} />
          ))}
        </List>
      )}
      <Text weight="semibold" size="sm">
        {t.rejected}
      </Text>
      {cell.rejected.length === 0 ? (
        <Text muted size="sm">
          {t.none}
        </Text>
      ) : (
        <List label={t.rejected}>
          {cell.rejected.map((route) => (
            <ListItem
              title={fullName(route)}
              description={`${route.route} · ${t.why(route.reason, poolName)}`}
            />
          ))}
        </List>
      )}
    </Stack>
  )
}

/** The groups of one tier, and the cell that the user selects in them. */
function TierDetails({
  t,
  name,
  cells,
  main
}: {
  t: Words
  name: Names
  cells: Cell[]
  main: Cell | undefined
}) {
  const has = (each: Group) => main !== undefined && each.cells.includes(main)
  // The group of the card goes first.
  const groups = group([...cells]).sort((a, b) => Number(has(b)) - Number(has(a)))
  const cell =
    cells.find((each) => cellKey(each) === read(selected)) ?? main ?? groups[0].cells[0]
  const shown = groups.find((each) => each.cells.includes(cell))!

  const label = ({ cells: [first, ...others] }: Group) =>
    others.length > 1
      ? `${domainName(t, first)} +${others.length}`
      : [first, ...others].map((each) => domainName(t, each)).join(', ')
  const summary = ({ cells: [{ primary }] }: Group) => {
    if (!primary) return t.noRouteShort
    const effort = primary.effort ? ` · ${t.effort}${primary.effort}` : ''
    return `${name(primary)}${effort}`
  }

  return (
    <Stack gap="sm">
      <List label={t.tasks}>
        {groups.map((each) => (
          <ListItem
            title={label(each)}
            description={summary(each)}
            current={each === shown}
            onPress={() => set(selected, cellKey(each.cells[0]))}
          />
        ))}
      </List>
      <Heading level={3}>{`${cell.tier}/${domainName(t, cell)}`}</Heading>
      {shown.cells.length > 1 && (
        <RadioGroup
          label={t.domain}
          orientation="horizontal"
          value={cellKey(cell)}
          options={shown.cells.map((each) => ({
            value: cellKey(each),
            label: domainName(t, each)
          }))}
          onChange={(value) => set(selected, value)}
        />
      )}
      <CellDetails t={t} cell={cell} />
    </Stack>
  )
}

/** A rejection that comes from the quota, not from the request. */
const fromQuota = (reason: string): boolean =>
  reason === 'pool_RED' ||
  reason === 'pool_UNKNOWN' ||
  reason === 'overflow_not_permitted' ||
  reason.startsWith('vetoed_by_') ||
  reason.startsWith('limited_by_')

function TierCard({
  t,
  name,
  tier,
  cells,
  subscription
}: {
  t: Words
  name: Names
  tier: string
  cells: Cell[]
  subscription: Subscription
}) {
  const find = (domain: string) => cells.find((cell) => cell.domain === domain)
  const main = find('coding') ?? find('*')
  const next = main?.alternatives[0]
  const skipped = main?.rejected.find((route) => fromQuota(route.reason))
  const open = read(opened) === tier
  return (
    <Card key={tier} title={tierText(t, tier)}>
      <Stack gap="xs">
        {!main && (
          <Text muted size="sm">
            {t.noCoding}
          </Text>
        )}
        {main?.primary && <Chosen t={t} name={name} route={main.primary} />}
        {main?.primary && <Text muted size="sm">{subscription(main.primary.pool)}</Text>}
        {main && !main.primary && (
          <Text tone="warning" size="sm">
            {t.noRoute}
          </Text>
        )}
        {!main?.primary && skipped && (
          <Text muted size="sm">
            {`${t.notUsed}${name(skipped)}. ${t.why(skipped.reason, poolName)}`}
          </Text>
        )}
        <Collapsible
          title={main?.primary ? `${t.ifBlocked}${next ? name(next) : t.noBackup}` : t.details}
          open={open}
          onChange={(next) => set(opened, next ? tier : null)}
        >
          {open && <TierDetails t={t} name={name} cells={cells} main={main} />}
        </Collapsible>
      </Stack>
    </Card>
  )
}

function WindowUse({ t, pool, window }: { t: Words; pool: string; window: Window }) {
  const label = windowText(t, window.window)
  // The bar and the text show the same number: the percentage that is left.
  const left =
    window.usedPct === null
      ? null
      : Math.round(Math.min(100, Math.max(0, 100 - window.usedPct)))
  return (
    <Stack gap="xs">
      <Text size="sm">
        {`${label}: ${left === null ? t.unknown : t.left(left)}`}
        {window.resetsAt !== null && ` · ${t.resets[0]}`}
        {window.resetsAt !== null && <RelativeTime at={window.resetsAt} />}
        {window.resetsAt !== null && t.resets[1]}
      </Text>
      {left !== null && <Progress label={`${pool} ${label}`} labelHidden value={left} />}
    </Stack>
  )
}

function PoolCard({ t, pool, title }: { t: Words; pool: Pool; title: string }) {
  return (
    <Card key={pool.pool} title={title}>
      <Stack gap="sm">
        <Row gap="sm" align="center" wrap>
          <Grade
            t={t}
            grade={pool.grade}
            text={pool.expiring && pool.grade === 'GREEN' ? t.useSoon : undefined}
          />
          {pool.expiring && pool.grade !== 'GREEN' && (
            <Text muted size="sm">
              {t.resetsSoon}
            </Text>
          )}
        </Row>
        {pool.unmetered && <Text size="sm">{t.noLimit}</Text>}
        {!pool.unmetered && pool.windows.length === 0 && (
          <Text muted size="sm">
            {t.unknown}
          </Text>
        )}
        {pool.windows.map((window) => (
          <WindowUse t={t} pool={title} window={window} />
        ))}
      </Stack>
    </Card>
  )
}

/** RED pools go last. The sort keeps the order of the data for all others. */
const redLast = (pools: Pool[]): Pool[] =>
  [...pools].sort((a, b) => Number(a.grade === 'RED') - Number(b.grade === 'RED'))

function Failure({ t, error }: { t: Words; error: ReadError }) {
  return (
    <Callout tone="warning" title={t.readFailed}>
      <Stack gap="xs">
        <Text size="sm">{t.error(error)}</Text>
        {error.kind === 'not_found' && (
          <Stack gap="xs">
            <Text size="sm">{t.install}</Text>
            <Code block>pip install .</Code>
            <Text size="sm">{t.findPath}</Text>
            <Code block>command -v modelier</Code>
          </Stack>
        )}
        {(error.kind === 'not_found' || error.kind === 'not_runnable') && (
          <Text size="sm">{t.setPath}</Text>
        )}
        {error.kind === 'failed' && <Text size="sm">{t.seeCause}</Text>}
      </Stack>
    </Callout>
  )
}

export default function Panel() {
  const t = words(env.locale)
  const current = read(state)
  const data = current?.data ?? null
  const leaders = current?.leaders ?? null
  // A worker that did not answer ends the wait, so that the button works again.
  const failed = read(lost)
  const loading = !failed && (current?.loading ?? true)
  const name = data ? names(t, data, leaders ?? []) : fullName
  const subscription = subscriptions(data?.pools ?? [])
  const age = failed || current?.error ? t.oldData : t.read

  return (
    <Stack gap="md">
      <Row justify="between" align="center" gap="sm" wrap>
        {loading ? (
          <Text muted size="sm">
            {t.reading}
          </Text>
        ) : current?.readAt ? (
          <Text muted size="sm">
            {age[0]}
            <RelativeTime at={current.readAt} />
            {age[1]}
          </Text>
        ) : (
          <Text muted size="sm">
            {t.noData}
          </Text>
        )}
        <Button
          size="sm"
          variant="outline"
          icon="refresh"
          disabled={loading}
          onPress={() => ask('status.read')}
        >
          {t.readAgain}
        </Button>
      </Row>

      {failed && (
        <Callout tone="warning" title={t.noAnswer}>
          <Text size="sm">{t.pressAgain}</Text>
        </Callout>
      )}
      {current?.error && <Failure t={t} error={current.error} />}
      {data && data.problems.length > 0 && (
        <Callout tone="warning" title={t.usageProblems}>
          <Box direction="column" gap="xs">
            {data.problems.map((problem) => (
              <Text size="sm">
                {`${poolName(problem.name)}: ${problemText(t, problem.reason)}`}
              </Text>
            ))}
          </Box>
        </Callout>
      )}

      {data && (
        <Tabs label={t.sections} value={read(tab)} onChange={(value) => set(tab, value)}>
          <Tab value="models" label={t.models}>
            <Stack gap="sm">
              {current?.priority && (
                <RadioGroup
                  label={t.priority}
                  value={current.priority}
                  disabled={read(changing) || loading}
                  options={PRIORITIES.map((key) => ({ value: key, ...t.priorities[key] }))}
                  onChange={(next) => void choose(next)}
                />
              )}
              {current?.priority && read(priorityError) && (
                <Text tone="warning" size="sm">
                  {t.priorityFailed}
                </Text>
              )}
              {leaders && (
                <LeaderCard t={t} name={name} leaders={leaders} subscription={subscription} />
              )}
              {tiers(data.cells).map(([tier, cells]) => (
                <TierCard t={t} name={name} tier={tier} cells={cells} subscription={subscription} />
              ))}
              {data.cells.length === 0 && (
                <Text muted size="sm">
                  {t.noTasks}
                </Text>
              )}
            </Stack>
          </Tab>
          <Tab value="usage" label={t.usage}>
            <Stack gap="sm">
              {redLast(data.pools).map((pool) => (
                <PoolCard t={t} pool={pool} title={subscription(pool.pool)} />
              ))}
              {data.pools.length === 0 && (
                <Text muted size="sm">
                  {t.noPools}
                </Text>
              )}
            </Stack>
          </Tab>
        </Tabs>
      )}

      {!data && !loading && !current?.error && <EmptyState title={t.noDataYet} icon="gauge" />}
    </Stack>
  )
}
