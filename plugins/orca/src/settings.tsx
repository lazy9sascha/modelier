// The Settings tab: shows current choices first with two-press removal, and an add form below.
import {
  atom,
  Box,
  Button,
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
  TIERS,
  type AvoidChoice,
  type ChoiceLists,
  type LimitChoice,
  type PinChoice,
  type Status
} from './protocol.ts'
import { domainText, tierText, windowText, type Words } from './words.ts'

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
  const seen = new Map<string, Model>()
  for (const cell of data.cells) {
    const candidates = [
      ...(cell.primary ? [cell.primary] : []),
      ...cell.alternatives,
      ...cell.rejected
    ]
    for (const item of candidates) {
      if (!seen.has(item.route)) seen.set(item.route, { model: item.model, agent: item.agent })
    }
  }
  const counts = new Map<string, number>()
  const raw = [...seen].map(([route, model]) => {
    const label = name(model)
    counts.set(label, (counts.get(label) ?? 0) + 1)
    return { route, label }
  })
  return raw.map(({ route, label }) => ({
    route,
    label: (counts.get(label) ?? 0) > 1 ? `${label} (${route})` : label
  }))
}

function scopeText(t: Words, item: { tiers?: string[]; domains?: string[] }): string {
  const parts: string[] = []
  if (item.tiers && item.tiers.length > 0) {
    parts.push(item.tiers.map((tier) => tierText(t, tier)).join(', '))
  } else {
    parts.push(t.allTiers)
  }
  if (item.domains && item.domains.length > 0) {
    parts.push(item.domains.map((domain) => domainText(t, domain)).join(', '))
  }
  return parts.join(' · ')
}

function GroupBox({
  t,
  title,
  items,
  busy,
  confirmId,
  onArmRemove,
  onRemove
}: {
  t: Words
  title: string
  items: { id: string; text: string; note?: string | null }[]
  busy: boolean
  confirmId: string | null
  onArmRemove: (id: string) => void
  onRemove: (id: string) => void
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
            {items.map((item, index) => {
              const armed = confirmId === item.id
              return (
                <Box key={item.id} gap="xs">
                  {index > 0 && <Separator />}
                  <Row justify="between" align="center" gap="sm">
                    <Box grow shrink gap="none">
                      <Text size="sm">{item.text}</Text>
                      {item.note && (
                        <Text muted size="xs">
                          {item.note}
                        </Text>
                      )}
                    </Box>
                    <Box shrink={false}>
                      <Button
                        key={`remove-${item.id}`}
                        size="xs"
                        variant={armed ? 'outline' : 'ghost'}
                        tone={armed ? 'danger' : 'neutral'}
                        disabled={busy}
                        onPress={() => {
                          if (armed) onRemove(item.id)
                          else onArmRemove(item.id)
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
  name,
  subscription,
  busy,
  error,
  confirmId,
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
  name: (model: Model) => string
  subscription: (pool: string) => string
  busy: boolean
  error: string | null
  confirmId: string | null
  onArmRemove: (id: string | null) => void
  onError: (message: string | null) => void
  onAddPin: (route: string, tier: string | null) => Promise<void>
  onAddAvoid: (route: string, tier: string | null) => Promise<void>
  onAddLimit: (pool: string, window: string, stopAt: number) => Promise<void>
  onRemove: (id: string) => Promise<void>
}) {
  if (!choices) {
    return (
      <Text muted size="sm">
        {t.noChoicesData}
      </Text>
    )
  }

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

  const canAdd = kind === 'limit' ? Boolean(activePool && activeWindow) : Boolean(activeRoute)

  const allEmpty =
    choices.pins.length === 0 &&
    choices.avoid.length === 0 &&
    choices.limits.length === 0 &&
    choices.notes.length === 0

  function submit() {
    onError(null)
    if (kind === 'pin' || kind === 'avoid') {
      if (!activeRoute) return
      const tier = activeTier === ALL ? null : activeTier
      if (kind === 'pin') void onAddPin(activeRoute, tier)
      else void onAddAvoid(activeRoute, tier)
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
      id: item.id,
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
      id: item.id,
      text: `${target} · ${scopeText(t, item)}`,
      note: item.note
    }
  }

  const formatLimit = (item: LimitChoice) => ({
    id: item.id,
    text: `${subscription(item.pool)} · ${windowText(t, item.window)} · ${t.stopAt(item.stopAt)}`,
    note: item.note
  })

  return (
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
            busy={busy}
            confirmId={confirmId}
            onArmRemove={onArmRemove}
            onRemove={(id) => void onRemove(id)}
          />
          <GroupBox
            t={t}
            title={t.avoidGroup}
            items={choices.avoid.map(formatAvoid)}
            busy={busy}
            confirmId={confirmId}
            onArmRemove={onArmRemove}
            onRemove={(id) => void onRemove(id)}
          />
          <GroupBox
            t={t}
            title={t.limitsGroup}
            items={choices.limits.map(formatLimit)}
            busy={busy}
            confirmId={confirmId}
            onArmRemove={onArmRemove}
            onRemove={(id) => void onRemove(id)}
          />
          <GroupBox
            t={t}
            title={t.notesGroup}
            items={choices.notes.map((note) => ({ id: note.id, text: note.text }))}
            busy={busy}
            confirmId={confirmId}
            onArmRemove={onArmRemove}
            onRemove={(id) => void onRemove(id)}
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
                  options={routeOptions.map((item) => ({ value: item.route, label: item.label }))}
                  onChange={(value) => set(formRoute, value)}
                />
                <Select
                  label={t.tier}
                  value={activeTier}
                  disabled={busy}
                  options={tierOptions}
                  onChange={(value) => set(formTier, value)}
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
                onChange={(value) => set(formPool, value)}
              />
              <Select
                label={t.window}
                value={activeWindow}
                disabled={busy}
                options={windowList.map((win) => ({
                  value: win.window,
                  label: windowText(t, win.window)
                }))}
                onChange={(value) => set(formWindow, value)}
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
            <Button size="sm" variant="solid" disabled={busy || !canAdd} onPress={submit}>
              {t.add}
            </Button>
            {error && (
              <Text tone="warning" size="xs">
                {error}
              </Text>
            )}
          </Row>
        </Stack>
      </Box>
    </Stack>
  )
}
