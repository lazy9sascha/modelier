// The Settings tab: shows current choices first with two-press removal, and an add form below.
import {
  atom,
  Box,
  Button,
  Callout,
  Input,
  RadioGroup,
  read,
  Row,
  Select,
  Separator,
  set,
  Stack,
  Text
} from 'orca'
import type { Model } from './names.ts'
import {
  DOMAINS,
  isAllScope,
  listedRoutes,
  sameJson,
  samePinScope,
  TIERS,
  type AvoidChoice,
  type ChoiceItem,
  type ChoiceLists,
  type LimitChoice,
  type PinChoice,
  type ReadError,
  type Status
} from './protocol.ts'
import { domainText, tierText, warningText, windowText, type Words } from './words.ts'

const ALL = '__all__'
const CHOICE_KINDS = ['pin', 'avoid', 'limit'] as const
type ChoiceKind = (typeof CHOICE_KINDS)[number]

const formKind = atom<ChoiceKind>('pin')
const formRoute = atom('')
const formTier = atom(ALL)
const formPool = atom('')
const formWindow = atom('')
const formPct = atom('80')

type RouteOption = { route: string; label: string }

function collectRoutes(data: Status, name: (model: Model) => string): RouteOption[] {
  const listed = listedRoutes(data)
  const counts = new Map<string, number>()
  const raw = listed.map(({ route, model, agent }) => {
    const label = name({ model, agent })
    counts.set(label, (counts.get(label) ?? 0) + 1)
    return { route, label }
  })
  return raw.map(({ route, label }) => ({
    route,
    label: (counts.get(label) ?? 0) > 1 ? `${label} (${route})` : label
  }))
}

function scopeText(t: Words, item: { tiers?: string[]; domains?: string[] }): string {
  const parts: string[] = [
    isAllScope(item.tiers, TIERS)
      ? t.allTiers
      : item.tiers!.map((tier) => tierText(t, tier)).join(', ')
  ]
  if (!isAllScope(item.domains, DOMAINS)) {
    parts.push(item.domains!.map((domain) => domainText(t, domain)).join(', '))
  }
  return parts.join(' · ')
}

function GroupBox({
  t,
  title,
  items,
  busy,
  confirmItem,
  onArmRemove,
  onRemove
}: {
  t: Words
  title: string
  items: { item: ChoiceItem; text: string; note?: string | null }[]
  busy: boolean
  confirmItem: ChoiceItem | null
  onArmRemove: (item: ChoiceItem) => void
  onRemove: (item: ChoiceItem) => void
}) {
  return (
    <Box border radius="md" background="card" padding="sm">
      <Stack gap="xs">
        <Text weight="semibold" size="sm">
          {title}
        </Text>
        {items.length === 0 ? (
          <Text muted size="xs">
            {t.none}
          </Text>
        ) : (
          <Stack gap="xs">
            {items.map((entry, index) => {
              const armed = confirmItem !== null && sameJson(confirmItem, entry.item)
              return (
                <Box key={entry.item.id} gap="xs">
                  {index > 0 && <Separator />}
                  <Row justify="between" align="center" gap="sm">
                    <Box grow shrink gap="none">
                      <Text size="sm">{entry.text}</Text>
                      {entry.note && (
                        <Text muted size="xs">
                          {entry.note}
                        </Text>
                      )}
                    </Box>
                    <Box shrink={false}>
                      <Button
                        key={`remove-${entry.item.id}`}
                        size="xs"
                        variant={armed ? 'outline' : 'ghost'}
                        tone={armed ? 'danger' : 'neutral'}
                        disabled={busy}
                        onPress={() => {
                          if (armed) onRemove(entry.item)
                          else onArmRemove(entry.item)
                        }}
                      >
                        {armed ? t.confirmRemove : t.remove}
                      </Button>
                    </Box>
                  </Row>
                </Box>
              )
            })}
          </Stack>
        )}
      </Stack>
    </Box>
  )
}

export function SettingsTab({
  t,
  data,
  choices,
  choicesError,
  warnings,
  name,
  subscription,
  busy,
  error,
  confirmItem,
  onArmRemove,
  onError,
  onAddPin,
  onAddAvoid,
  onAddLimit,
  onRemove
}: {
  t: Words
  data: Status
  choices: ChoiceLists | null
  choicesError: ReadError | null
  warnings: string[]
  name: (model: Model) => string
  subscription: (pool: string) => string
  busy: boolean
  error: string | null
  confirmItem: ChoiceItem | null
  onArmRemove: (item: ChoiceItem | null) => void
  onError: (message: string | null) => void
  onAddPin: (route: string, tier: string | null) => Promise<void>
  onAddAvoid: (route: string, tier: string | null) => Promise<void>
  onAddLimit: (pool: string, window: string, stopAt: number) => Promise<void>
  onRemove: (item: ChoiceItem) => Promise<void>
}) {
  const routeOptions = collectRoutes(data, name)
  const routeNames = new Map(routeOptions.map((item) => [item.route, item.label]))
  const statusTiers = TIERS.filter((tier) => data.cells.some((cell) => cell.tier === tier))
  const tierOptions = [
    { value: ALL, label: t.allTiers },
    ...statusTiers.map((tier) => ({ value: tier, label: tierText(t, tier) }))
  ]
  const limitPools = data.pools.filter(
    (pool) => !pool.unmetered && pool.windows.some((win) => win.window !== 'balance')
  )

  const kind = read(formKind)
  const activeRoute = routeOptions.some((o) => o.route === read(formRoute))
    ? read(formRoute)
    : (routeOptions[0]?.route ?? '')
  const activeTier = tierOptions.some((o) => o.value === read(formTier)) ? read(formTier) : ALL
  const activePool = limitPools.find((p) => p.pool === read(formPool)) ?? limitPools[0]
  const windowList = (activePool?.windows ?? []).filter((win) => win.window !== 'balance')
  const activeWindow = windowList.some((w) => w.window === read(formWindow))
    ? read(formWindow)
    : (windowList[0]?.window ?? '')

  const stale = Boolean(choicesError)
  const locked = busy || stale
  const selectedTier = activeTier === ALL ? null : activeTier
  const duplicatePin =
    kind === 'pin' &&
    Boolean(activeRoute) &&
    (choices?.pins ?? []).some((pin) => samePinScope(pin, activeRoute, selectedTier))
  const matchingLimits =
    kind === 'limit' && activePool && activeWindow
      ? (choices?.limits ?? []).filter(
          (item) => item.pool === activePool.pool && item.window === activeWindow
        )
      : []
  const multipleLimits = matchingLimits.length > 1
  const replacingLimit = matchingLimits.length === 1

  const hasTarget = kind === 'limit' ? Boolean(activePool && activeWindow) : Boolean(activeRoute)
  const canAdd = Boolean(choices) && !stale && hasTarget && !duplicatePin && !multipleLimits

  const allEmpty =
    choices !== null &&
    choices.pins.length === 0 &&
    choices.avoid.length === 0 &&
    choices.limits.length === 0 &&
    choices.notes.length === 0

  function submit() {
    onError(null)
    if (!canAdd) return
    if (kind === 'pin' || kind === 'avoid') {
      if (kind === 'pin') void onAddPin(activeRoute, selectedTier)
      else void onAddAvoid(activeRoute, selectedTier)
      return
    }
    if (!activePool || !activeWindow) return
    const raw = read(formPct).trim()
    const pct = Number(raw)
    if (!/^\d+(?:\.\d+)?$/.test(raw) || !Number.isFinite(pct) || pct < 1 || pct > 100) {
      onError(t.invalidPct)
      return
    }
    void onAddLimit(activePool.pool, activeWindow, pct)
  }

  const formatPin = (item: PinChoice) => {
    const model = routeNames.get(item.route) ?? item.route
    const effort = item.effort ? ` · ${t.effort}${item.effort}` : ''
    return {
      item,
      text: `${model} · ${scopeText(t, item)}${effort}`,
      note: item.note
    }
  }

  const formatAvoid = (item: AvoidChoice) => {
    const target =
      item.target === 'route'
        ? (routeNames.get(item.name) ?? item.name)
        : item.target === 'vendor'
          ? `${t.vendor}: ${item.name}`
          : `${t.pool}: ${subscription(item.name)}`
    return {
      item,
      text: `${target} · ${scopeText(t, item)}`,
      note: item.note
    }
  }

  const formatLimit = (item: LimitChoice) => ({
    item,
    text: `${subscription(item.pool)} · ${windowText(t, item.window)} · ${t.stopAt(item.stopAt)}`,
    note: item.note
  })

  const formHint =
    error ??
    (duplicatePin ? t.alreadyExists : multipleLimits ? t.multipleLimits : null)

  return (
    <Stack gap="sm">
      {warnings.length > 0 && (
        <Callout tone="warning" title={t.warningsTitle}>
          <Stack gap="xs">
            {warnings.map((warning) => (
              <Text size="sm">{warningText(t, warning)}</Text>
            ))}
          </Stack>
        </Callout>
      )}

      {choices !== null && choicesError && (
        <Text tone="warning" size="sm">
          {t.choicesReadFailed}
        </Text>
      )}

      {!choices ? (
        <Stack gap="xs">
          {error && (
            <Text tone="warning" size="sm">
              {error}
            </Text>
          )}
          <Text muted size="sm">
            {t.noChoicesData}
          </Text>
        </Stack>
      ) : (
        <Stack gap="sm">
          {allEmpty ? (
            <Text muted size="sm">
              {t.noChoicesYet}
            </Text>
          ) : (
            <Stack gap="sm">
              <GroupBox
                t={t}
                title={t.pinsGroup}
                items={choices.pins.map(formatPin)}
                busy={locked}
                confirmItem={stale ? null : confirmItem}
                onArmRemove={onArmRemove}
                onRemove={(item) => void onRemove(item)}
              />
              <GroupBox
                t={t}
                title={t.avoidGroup}
                items={choices.avoid.map(formatAvoid)}
                busy={locked}
                confirmItem={stale ? null : confirmItem}
                onArmRemove={onArmRemove}
                onRemove={(item) => void onRemove(item)}
              />
              <GroupBox
                t={t}
                title={t.limitsGroup}
                items={choices.limits.map(formatLimit)}
                busy={locked}
                confirmItem={stale ? null : confirmItem}
                onArmRemove={onArmRemove}
                onRemove={(item) => void onRemove(item)}
              />
              <GroupBox
                t={t}
                title={t.notesGroup}
                items={choices.notes.map((note) => ({ item: note, text: note.text }))}
                busy={locked}
                confirmItem={stale ? null : confirmItem}
                onArmRemove={onArmRemove}
                onRemove={(item) => void onRemove(item)}
              />
            </Stack>
          )}

          <Box border radius="md" background="card" padding="sm">
            <Stack gap="md">
              <Text weight="semibold" size="sm">
                {t.addChoice}
              </Text>
              <RadioGroup
                label={t.choiceType}
                labelHidden
                orientation="horizontal"
                value={kind}
                disabled={busy}
                options={CHOICE_KINDS.map((value) => ({ value, label: t.choiceTypes[value] }))}
                onChange={(value) => {
                  set(formKind, value as ChoiceKind)
                  onError(null)
                }}
              />
              {kind !== 'limit' ? (
                routeOptions.length > 0 ? (
                  <Stack gap="md">
                    <Select
                      label={t.model}
                      value={activeRoute}
                      disabled={busy}
                      options={routeOptions.map((item) => ({
                        value: item.route,
                        label: item.label
                      }))}
                      onChange={(value) => {
                        set(formRoute, value)
                        onError(null)
                      }}
                    />
                    <Select
                      label={t.tier}
                      value={activeTier}
                      disabled={busy}
                      options={tierOptions}
                      onChange={(value) => {
                        set(formTier, value)
                        onError(null)
                      }}
                    />
                  </Stack>
                ) : (
                  <Text muted size="xs">
                    {t.noRoute}
                  </Text>
                )
              ) : limitPools.length > 0 ? (
                <Stack gap="md">
                  <Select
                    label={t.pool}
                    value={activePool.pool}
                    disabled={busy}
                    options={limitPools.map((pool) => ({
                      value: pool.pool,
                      label: subscription(pool.pool)
                    }))}
                    onChange={(value) => {
                      set(formPool, value)
                      onError(null)
                    }}
                  />
                  <Select
                    label={t.window}
                    value={activeWindow}
                    disabled={busy}
                    options={windowList.map((win) => ({
                      value: win.window,
                      label: windowText(t, win.window)
                    }))}
                    onChange={(value) => {
                      set(formWindow, value)
                      onError(null)
                    }}
                  />
                  <Input
                    label={t.limitPct}
                    value={read(formPct)}
                    placeholder="80"
                    disabled={busy}
                    invalid={error === t.invalidPct}
                    onChange={(value) => {
                      set(formPct, value)
                      if (error === t.invalidPct) onError(null)
                    }}
                    onSubmit={submit}
                  />
                </Stack>
              ) : (
                <Text muted size="xs">
                  {t.noPools}
                </Text>
              )}
              <Row justify="between" align="center" gap="sm">
                <Button size="sm" variant="solid" disabled={locked || !canAdd} onPress={submit}>
                  {replacingLimit ? t.replace : t.add}
                </Button>
                {formHint && (
                  <Text tone="warning" size="xs">
                    {formHint}
                  </Text>
                )}
              </Row>
            </Stack>
          </Box>
        </Stack>
      )}
    </Stack>
  )
}
