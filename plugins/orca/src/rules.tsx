// The Rules tab: shows quota sources, grade rules, selection order and benchmark scores.
import {
  Badge,
  Box,
  Button,
  Link,
  Row,
  Stack,
  Table,
  Text,
  type TableColumn,
  type TableRow,
  type Tone
} from 'orca'
import type { Model } from './names.ts'
import type { ModelScore, Rules, ScoreValue, ScoresState, Status } from './protocol.ts'
import { gradeText, sourceText, type Words } from './words.ts'

const pad2 = (hour: number): string => String(hour).padStart(2, '0')

function isHttpsUrl(url: string): boolean {
  try {
    return new URL(url).protocol === 'https:'
  } catch {
    return false
  }
}

function formatLocalTime(ms: number, locale: string): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'short',
    timeStyle: 'short'
  }).format(new Date(ms))
}

function formatIntegerScore(score: ScoreValue | null): string {
  return score ? `${Math.round(score.value)} (#${score.rank})` : '-'
}

function formatDecimalScore(score: ScoreValue | null): string {
  return score ? `${score.value.toFixed(1)} (#${score.rank})` : '-'
}

function formatIndexScore(score: ScoreValue | null): string {
  if (!score) return '-'
  const value = Number.isInteger(score.value)
    ? String(score.value)
    : String(Number(score.value.toFixed(2)))
  return `${value} (#${score.rank})`
}

function hasAnyScore(model: ModelScore): boolean {
  return Boolean(model.arenaCode || model.arenaWork || model.epochIndex || model.aaCodingAgent)
}

function sortModels(models: readonly ModelScore[]): ModelScore[] {
  return [...models].sort((a, b) => {
    if (a.arenaCode === null && b.arenaCode === null) return 0
    if (a.arenaCode === null) return 1
    if (b.arenaCode === null) return -1
    return b.arenaCode.value - a.arenaCode.value
  })
}

function quietText(t: Words, rules: Rules): string | null {
  if (rules.quietHours === undefined) return null
  if (rules.quietHours === null) return t.quietHoursNone
  const [start, end] = rules.quietHours
  return t.quietHoursRange(`${pad2(start)}:00–${pad2(end)}:00`, rules.timezone)
}

function expiringText(t: Words, rules: Rules): string | null {
  if (rules.expiringHours !== undefined && rules.expiringMaxPct !== undefined) {
    return t.expiringRule(rules.expiringHours, rules.expiringMaxPct)
  }
  if (rules.expiringHours !== undefined) return t.expiringHoursOnly(rules.expiringHours)
  if (rules.expiringMaxPct !== undefined) return t.expiringMaxOnly(rules.expiringMaxPct)
  return null
}

function gradeRows(t: Words, rules: Rules | undefined): { grade: string; tone: Tone; range: string }[] {
  if (!rules) return []
  const rows: { grade: string; tone: Tone; range: string }[] = []
  if (rules.amber !== undefined) {
    rows.push({ grade: 'GREEN', tone: 'success', range: t.gradeBelow(rules.amber) })
    if (rules.red === undefined || rules.amber < rules.red || rules.red < 100) {
      rows.push({
        grade: 'AMBER',
        tone: 'warning',
        range:
          rules.red !== undefined ? t.gradeRange(rules.amber, rules.red) : t.gradeFrom(rules.amber)
      })
    }
  }
  if (rules.red !== undefined) {
    rows.push({ grade: 'RED', tone: 'danger', range: t.gradeAbove(rules.red) })
  }
  return rows
}

function ruleLines(t: Words, rules: Rules | undefined, hasGrades: boolean): string[] {
  if (!rules) return []
  const lines: string[] = []
  if (hasGrades) lines.push(t.paceEarlyAmber)
  if (rules.dailyPct !== undefined) lines.push(t.dailyShare(rules.dailyPct))
  const expiring = expiringText(t, rules)
  if (expiring) lines.push(expiring)
  const quiet = quietText(t, rules)
  if (quiet) lines.push(quiet)
  if (rules.mode === 'block') lines.push(t.modeBlock)
  else if (rules.mode === 'warn') lines.push(t.modeWarn)
  return lines
}

function ScoresSection({
  t,
  scores,
  name,
  locale,
  onRetry
}: {
  t: Words
  scores: ScoresState | null
  name: (model: Model) => string
  locale: string
  onRetry: () => void
}) {
  const data = scores?.data ?? null
  const withScores = data ? sortModels(data.models.filter(hasAnyScore)) : []
  const withoutScores = data ? data.models.filter((model) => !hasAnyScore(model)) : []

  const columns: TableColumn[] = [
    { key: 'model', label: t.scoreColumns.model, width: 'auto' },
    { key: 'arenaCode', label: t.scoreColumns.arenaCode, align: 'end', width: 'auto' },
    { key: 'arenaWork', label: t.scoreColumns.arenaWork, align: 'end', width: 'auto' },
    { key: 'epoch', label: t.scoreColumns.epoch, align: 'end', width: 'auto' },
    { key: 'aa', label: t.scoreColumns.aa, align: 'end', width: 'auto' }
  ]

  const rows: TableRow[] = withScores.map((entry) => {
    const label = name({ model: entry.model, agent: entry.agent })
    return {
      key: entry.model,
      cells: {
        model: entry.arenaEffort ? `${label} · ${entry.arenaEffort}` : label,
        arenaCode: formatIntegerScore(entry.arenaCode),
        arenaWork: formatIntegerScore(entry.arenaWork),
        epoch: formatDecimalScore(entry.epochIndex),
        aa: formatIndexScore(entry.aaCodingAgent)
      }
    }
  })

  return (
    <Box border radius="md" background="card" padding="sm">
      <Stack gap="xs">
        <Text weight="semibold" size="sm">
          {t.scoresTitle}
        </Text>

        {scores?.loading && (
          <Text muted size="sm">
            {t.readingScores}
          </Text>
        )}

        {!scores?.loading && scores?.error?.cause === 'needs_models' && (
          <Text tone="warning" size="sm">
            {t.scoresUpdateModelier}
          </Text>
        )}

        {!scores?.loading && scores?.error && scores.error.cause !== 'needs_models' && (
          <Row justify="between" align="center" gap="sm">
            <Text tone="warning" size="sm">
              {t.scoresFailed}
            </Text>
            <Button size="xs" variant="outline" onPress={onRetry}>
              {t.tryAgain}
            </Button>
          </Row>
        )}

        {rows.length > 0 && (
          <Table
            label={t.scoresTitle}
            columns={columns}
            rows={rows}
            selectionMode="none"
            maxHeight="lg"
          />
        )}

        {withoutScores.length > 0 && (
          <Text muted size="xs">
            {t.noPublicScore(
              withoutScores.map((entry) => name({ model: entry.model, agent: entry.agent })).join(', ')
            )}
          </Text>
        )}

        {data && data.sources.length > 0 ? (
          <Stack gap="xs">
            {data.sources.map((source) => (
              <Row key={source.key} gap="xs" wrap align="center">
                {isHttpsUrl(source.url) ? (
                  <Link href={source.url}>{source.credit}</Link>
                ) : (
                  <Text size="xs">{source.credit}</Text>
                )}
                <Text muted size="xs">
                  {`${source.license} · ${formatLocalTime(source.fetchedAt, locale)}`}
                </Text>
              </Row>
            ))}
          </Stack>
        ) : (
          <Row gap="sm" wrap>
            <Link href="https://arena.ai">Arena</Link>
            <Link href="https://epoch.ai/benchmarks">Epoch AI</Link>
            <Link href="https://artificialanalysis.ai">Artificial Analysis</Link>
          </Row>
        )}

        <Text size="sm">{t.scoresExplain}</Text>
      </Stack>
    </Box>
  )
}

export function RulesTab({
  t,
  data,
  subscription,
  scores,
  name,
  locale,
  onRetryScores
}: {
  t: Words
  data: Status
  subscription: (pool: string) => string
  scores: ScoresState | null
  name: (model: Model) => string
  locale: string
  onRetryScores: () => void
}) {
  const sourced = data.pools.filter((pool) => pool.source !== undefined)
  const grades = gradeRows(t, data.rules)
  const lines = ruleLines(t, data.rules, grades.length > 0)

  return (
    <Stack gap="sm">
      {sourced.length > 0 && (
        <Box border radius="md" background="card" padding="sm">
          <Stack gap="xs">
            <Text weight="semibold" size="sm">
              {t.sourcesTitle}
            </Text>
            {sourced.map((pool) => (
              <Row key={pool.pool} justify="between" align="center" gap="sm">
                <Text size="sm">{subscription(pool.pool)}</Text>
                <Text muted size="sm">
                  {sourceText(t, pool.source ?? null)}
                </Text>
              </Row>
            ))}
          </Stack>
        </Box>
      )}

      {(grades.length > 0 || lines.length > 0) && (
        <Box border radius="md" background="card" padding="sm">
          <Stack gap="xs">
            <Text weight="semibold" size="sm">
              {t.gradesTitle}
            </Text>
            {grades.map((row) => (
              <Row key={row.grade} justify="between" align="center" gap="sm">
                <Badge tone={row.tone}>{gradeText(t, row.grade)}</Badge>
                <Text size="sm">{row.range}</Text>
              </Row>
            ))}
            {lines.map((line) => (
              <Text size="sm">{line}</Text>
            ))}
          </Stack>
        </Box>
      )}

      <Box border radius="md" background="card" padding="sm">
        <Stack gap="xs">
          <Text weight="semibold" size="sm">
            {t.selectionTitle}
          </Text>
          {t.selectionSteps.map((step) => (
            <Text size="sm">{step}</Text>
          ))}
        </Stack>
      </Box>

      <ScoresSection
        t={t}
        scores={scores}
        name={name}
        locale={locale}
        onRetry={onRetryScores}
      />
    </Stack>
  )
}
