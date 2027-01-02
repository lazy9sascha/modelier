// The panel shows the last read. State is in memory, except the selected tab and open tier.
import {
  atom,
  Badge,
  Box,
  Callout,
  Code,
  EmptyState,
  env,
  Heading,
  IconButton,
  List,
  ListItem,
  plugin,
  Progress,
  RadioGroup,
  read,
  RelativeTime,
  Row,
  Separator,
  set,
  Stack,
  Tab,
  Tabs,
  Text,
  type PanelContext,
  type Tone
} from 'orca'
import { modelNames, poolName, poolNames, type Model } from './names.ts'
import {
  PRIORITIES,
  sameJson,
  TIERS,
  type Cell,
  type ChoiceItem,
  type Leader,
  type Pool,
  type Priority,
  type ReadError,
  type Route,
  type Scores,
  type ScoresState,
  type State,
  type Status,
  type Window
} from './protocol.ts'
import { RulesTab } from './rules.tsx'
import { SettingsTab } from './settings.tsx'
import {
  domainText,
  formatReason,
  gradeText,
  problemText,
  tierText,
  windowText,
  words,
  type Words
} from './words.ts'

const state = atom<State | null>(null)
const scoresState = atom<ScoresState | null>(null)
/** The message of a request to the worker that failed. */
const lost = atom(false)
/** Persisted across reloads so a data update never switches away from the active tab. */
const tab = atom('tab', 'models', { persist: 'plugin' })
/** The tier with open details. Only one opens, so that all data stays below the limits of Orca. */
const opened = atom<string | null>('opened', null, { persist: 'plugin' })
/** The key of a cell, not of a group: a new read can move the cell to a different group. */
const selected = atom<string | null>(null)
const changing = atom(false)
const priorityError = atom(false)
const choiceError = atom<string | null>(null)
const confirmRemoveItem = atom<ChoiceItem | null>(null)

function syncConfirm(next: State): void {
  const armed = read(confirmRemoveItem)
  if (!armed) return
  if (next.choicesError) {
    set(confirmRemoveItem, null)
    return
  }
  const choices = next.choices
  const stillSame =
    choices !== null &&
    choices !== undefined &&
    [...choices.pins, ...choices.avoid, ...choices.limits, ...choices.notes].some((item) =>
      sameJson(armed, item)
    )
  if (!stillSame) set(confirmRemoveItem, null)
}

async function ask(name: 'status.get' | 'status.read'): Promise<void> {
  if (name === 'status.read') {
    set(priorityError, false)
    set(choiceError, null)
  }
  try {
    const next = await plugin.request(name)
    set(state, next)
    syncConfirm(next)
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
    syncConfirm(result.state)
    set(lost, false)
    set(priorityError, !result.ok)
  } catch {
    set(lost, true)
  } finally {
    set(changing, false)
  }
}

async function mutateChoice(
  fallbackMessage: string,
  run: () => Promise<{ state: State; ok: boolean }>,
  onSuccess?: () => void
): Promise<void> {
  set(changing, true)
  set(choiceError, null)
  try {
    const result = await run()
    set(state, result.state)
    syncConfirm(result.state)
    set(lost, false)
    if (result.ok) {
      onSuccess?.()
    } else {
      set(choiceError, fallbackMessage)
    }
  } catch {
    set(choiceError, fallbackMessage)
  } finally {
    set(changing, false)
  }
}

async function askScores(
  name: 'scores.get' | 'scores.read',
  input?: { force?: boolean }
): Promise<void> {
  try {
    const next =
      name === 'scores.read'
        ? await plugin.request('scores.read', input)
        : await plugin.request('scores.get')
    set(scoresState, next)
  } catch {
    set(scoresState, {
      data: read(scoresState)?.data ?? null,
      readAt: read(scoresState)?.readAt ?? null,
      error: { kind: 'failed', message: 'The plugin worker did not answer.' },
      loading: false
    })
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('status.changed', () => void ask('status.get')))
  ctx.subscriptions.push(plugin.on('scores.changed', () => void askScores('scores.get')))
  void ask('status.get')
  if (read(tab) === 'rules') void askScores('scores.read')
}

const cellKey = (cell: Cell): string => `${cell.tier}/${cell.domain}`
const domainName = (t: Words, cell: Cell): string => domainText(t, cell.domain)

/** The cells of one tier, one primary route and one effort. `cells` is never empty. */
type Group = { cells: Cell[] }

function group(cells: Cell[]): Group[] {
  const members = new Map<string, Cell[]>()
  for (const cell of cells) {
    // Without quota data in the key, a group stays the same when only the quota changes.
    const key = JSON.stringify([cell.tier, cell.primary?.route, cell.primary?.effort])
    const found = members.get(key)
    if (found) found.push(cell)
    else members.set(key, [cell])
  }
  return [...members].map(([, found]) => ({
    // `other` goes last. The sort keeps the order of the other domains.
    cells: found.sort((a, b) => Number(a.domain === '*') - Number(b.domain === '*'))
  }))
}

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

function names(t: Words, data: Status, leaders: Leader[], scores: Scores | null): Names {
  const routes = data.cells.flatMap((cell) => [
    ...(cell.primary ? [cell.primary] : []),
    ...cell.alternatives,
    ...cell.rejected
  ])
  return modelNames([...routes, ...leaders, ...(scores?.models ?? [])], t.free)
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

function LeaderBox({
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
    <Box border radius="md" background="card" paddingX="sm" paddingY="xs">
      {first ? (
        <Stack gap="xs">
          <Row justify="between" align="center" gap="sm">
            <Box direction="row" gap="xs" align="center" grow shrink>
              <Text muted size="sm">
                {t.leader}
              </Text>
              <Text weight="semibold" size="sm" truncate>
                {name(first)}
              </Text>
            </Box>
            <Box shrink={false}>
              <Grade t={t} grade={first.grade} />
            </Box>
          </Row>
          <Text muted size="xs">
            {[
              subscription(first.pool),
              first.effort ? `${t.effort}${first.effort}` : null,
              next ? `${t.nextLeader}${name(next)}` : null
            ]
              .filter(Boolean)
              .join(' · ')}
          </Text>
        </Stack>
      ) : (
        <Row justify="between" align="center" gap="sm">
          <Text muted size="sm">
            {t.leader}
          </Text>
          <Text tone="warning" size="sm">
            {t.noLeader}
          </Text>
        </Row>
      )}
    </Box>
  )
}

function describe(t: Words, route: Route): string {
  const effort = route.effort ? `${t.effort}${route.effort} · ` : ''
  return `${effort}${gradeText(t, route.grade)} · ${formatReason(t, route.reason, poolName)}`
}

/** Alternatives, rejections and warnings of one cell (the primary is on the row above). */
function CellDetails({ t, name, cell }: { t: Words; name: Names; cell: Cell }) {
  return (
    <Stack gap="sm">
      {cell.warnings.map((warning) => (
        <Text tone="warning" size="sm">
          {warning}
        </Text>
      ))}
      {!cell.primary && (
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
            <ListItem title={name(route)} description={describe(t, route)} />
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
            <ListItem title={name(route)} description={t.why(route.reason, poolName)} />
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
  // The group of the row goes first.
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
      {shown.cells.length > 1 && <Heading level={3}>{domainName(t, cell)}</Heading>}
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
      <CellDetails t={t} name={name} cell={cell} />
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

function TierRow({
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
  const skipped = main?.rejected.find((route) => fromQuota(route.reason))
  const open = read(opened) === tier
  const label = tierText(t, tier)

  return (
    <Stack gap="xs">
      <Row justify="between" align="center" gap="sm">
        <Box direction="row" gap="xs" align="center" grow shrink>
          <Box shrink={false}>
            <Text muted size="sm" truncate>
              {label}
            </Text>
          </Box>
          {main?.primary && (
            <Text weight="semibold" size="sm" truncate>
              {name(main.primary)}
            </Text>
          )}
          {!main && (
            <Text muted size="sm" truncate>
              {t.noCoding}
            </Text>
          )}
          {main && !main.primary && (
            <Text tone="warning" size="sm" truncate>
              {t.noRoute}
            </Text>
          )}
        </Box>
        <Box direction="row" gap="xs" align="center" shrink={false}>
          {main?.primary && <Grade t={t} grade={main.primary.grade} />}
          <IconButton
            icon={open ? 'collapse' : 'expand'}
            label={`${label} ${open ? t.hideDetails : t.details}`}
            size="xs"
            variant="ghost"
            onPress={() => set(opened, open ? null : tier)}
          />
        </Box>
      </Row>
      {main?.primary && (
        <Text muted size="xs">
          {main.primary.effort
            ? `${subscription(main.primary.pool)} · ${t.effort}${main.primary.effort}`
            : subscription(main.primary.pool)}
        </Text>
      )}
      {!main?.primary && skipped && (
        <Text muted size="xs">
          {`${t.notUsed}${name(skipped)}. ${t.why(skipped.reason, poolName)}`}
        </Text>
      )}
      {open && <TierDetails t={t} name={name} cells={cells} main={main} />}
    </Stack>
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
      <Text size="xs">
        {`${label}: ${left === null ? t.unknown : t.left(left)}`}
        {window.resetsAt !== null && ` · ${t.resets[0]}`}
        {window.resetsAt !== null && <RelativeTime at={window.resetsAt} />}
        {window.resetsAt !== null && t.resets[1]}
      </Text>
      {left !== null && <Progress label={`${pool} ${label}`} labelHidden value={left} />}
    </Stack>
  )
}

function PoolBox({ t, pool, title }: { t: Words; pool: Pool; title: string }) {
  return (
    <Box key={pool.pool} border radius="md" background="card" padding="sm">
      <Stack gap="xs">
        <Row justify="between" align="center" gap="sm">
          <Box grow shrink>
            <Text weight="semibold" size="sm" truncate>
              {title}
            </Text>
          </Box>
          <Box direction="row" gap="xs" align="center" shrink={false}>
            {pool.expiring && pool.grade !== 'GREEN' && (
              <Text muted size="xs">
                {t.resetsSoon}
              </Text>
            )}
            <Grade
              t={t}
              grade={pool.grade}
              text={pool.expiring && pool.grade === 'GREEN' ? t.useSoon : undefined}
            />
          </Box>
        </Row>
        {pool.unmetered && (
          <Text muted size="xs">
            {t.noLimit}
          </Text>
        )}
        {!pool.unmetered && pool.windows.length === 0 && (
          <Text muted size="xs">
            {t.unknown}
          </Text>
        )}
        {pool.windows.map((window) => (
          <WindowUse t={t} pool={title} window={window} />
        ))}
      </Stack>
    </Box>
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
  const scores = read(scoresState)
  const data = current?.data ?? null
  const leaders = current?.leaders ?? null
  // A worker that did not answer ends the wait, so that the button works again.
  const failed = read(lost)
  const loading = !failed && (current?.loading ?? true)
  const busy = read(changing) || loading
  const name = data
    ? names(t, data, leaders ?? [], scores?.data ?? null)
    : (model: Model) => model.model
  const subscription = subscriptions(data?.pools ?? [])
  const age = failed || current?.error ? t.oldData : t.read
  const tierList = data ? tiers(data.cells) : []
  const activeTab = read(tab)

  return (
    <Stack gap="sm">
      <Row justify="between" align="center" gap="sm">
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
        <IconButton
          icon="refresh"
          label={t.readAgain}
          size="xs"
          variant="ghost"
          disabled={loading}
          onPress={() => ask('status.read')}
        />
      </Row>

      {failed && (
        <Callout tone="warning" title={t.noAnswer}>
          <Text size="sm">{t.pressAgain}</Text>
        </Callout>
      )}
      {current?.error && <Failure t={t} error={current.error} />}

      {data && (
        <Tabs
          label={t.sections}
          value={activeTab}
          onChange={(value) => {
            set(tab, value)
            set(confirmRemoveItem, null)
            set(choiceError, null)
            if (value === 'rules') void askScores('scores.read')
          }}
        >
          <Tab value="models" label={t.models}>
            {activeTab === 'models' ? (
              <Stack gap="sm">
                {current?.priority && (
                  <Stack gap="xs">
                    <RadioGroup
                      label={t.priority}
                      labelHidden
                      orientation="horizontal"
                      value={current.priority}
                      disabled={busy}
                      options={PRIORITIES.map((key) => ({
                        value: key,
                        label: t.priorities[key].label
                      }))}
                      onChange={(next) => void choose(next)}
                    />
                    <Text muted size="xs">
                      {t.priorities[current.priority].description}
                    </Text>
                  </Stack>
                )}
                {current?.priority && read(priorityError) && (
                  <Text tone="warning" size="sm">
                    {t.priorityFailed}
                  </Text>
                )}
                {leaders && (
                  <LeaderBox t={t} name={name} leaders={leaders} subscription={subscription} />
                )}
                {tierList.length > 0 ? (
                  <Box border radius="md" background="card" paddingX="sm" paddingY="xs">
                    <Stack gap="xs">
                      {tierList.map(([tier, cells], index) => (
                        <Box key={tier} gap="xs">
                          {index > 0 && <Separator />}
                          <TierRow
                            t={t}
                            name={name}
                            tier={tier}
                            cells={cells}
                            subscription={subscription}
                          />
                        </Box>
                      ))}
                    </Stack>
                  </Box>
                ) : (
                  <Text muted size="sm">
                    {t.noTasks}
                  </Text>
                )}
              </Stack>
            ) : null}
          </Tab>
          <Tab value="usage" label={t.usage}>
            {activeTab === 'usage' ? (
              <Stack gap="sm">
                {data.problems.length > 0 && (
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
                {redLast(data.pools).map((pool) => (
                  <PoolBox t={t} pool={pool} title={subscription(pool.pool)} />
                ))}
                {data.pools.length === 0 && (
                  <Text muted size="sm">
                    {t.noPools}
                  </Text>
                )}
              </Stack>
            ) : null}
          </Tab>
          <Tab value="settings" label={t.settings}>
            {activeTab === 'settings' ? (
              <SettingsTab
                t={t}
                data={data}
                choices={current?.choices ?? null}
                choicesError={current?.choicesError ?? null}
                warnings={current?.choiceWarnings ?? []}
                name={name}
                subscription={subscription}
                busy={busy}
                error={read(choiceError)}
                confirmItem={read(confirmRemoveItem)}
                onArmRemove={(item) => set(confirmRemoveItem, item)}
                onError={(message) => set(choiceError, message)}
                onAddPin={(route, tier) =>
                  mutateChoice(t.choiceFailed, () => plugin.request('choices.pin', { route, tier }))
                }
                onAddAvoid={(route, tier) =>
                  mutateChoice(t.choiceFailed, () =>
                    plugin.request('choices.avoid', { route, tier })
                  )
                }
                onAddLimit={(pool, window, stopAt) =>
                  mutateChoice(t.choiceFailed, () =>
                    plugin.request('choices.limit', { pool, window, stopAt })
                  )
                }
                onRemove={(item) =>
                  mutateChoice(
                    t.choiceFailed,
                    () => plugin.request('choices.remove', { item }),
                    () => set(confirmRemoveItem, null)
                  )
                }
              />
            ) : null}
          </Tab>
          <Tab value="rules" label={t.rules}>
            {activeTab === 'rules' ? (
              <RulesTab
                t={t}
                data={data}
                subscription={subscription}
                scores={scores}
                name={name}
                locale={env.locale}
                onRetryScores={() => void askScores('scores.read', { force: true })}
              />
            ) : null}
          </Tab>
        </Tabs>
      )}

      {!data && !loading && !current?.error && <EmptyState title={t.noDataYet} icon="gauge" />}
    </Stack>
  )
}
