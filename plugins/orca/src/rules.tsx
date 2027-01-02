// The Rules tab: shows quota sources, grade rules, selection order and benchmark sources.
import { Badge, Box, Link, Row, Stack, Text, type Tone } from 'orca'
import type { Rules, Status } from './protocol.ts'
import { gradeText, sourceText, type Words } from './words.ts'

const pad2 = (hour: number): string => String(hour).padStart(2, '0')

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

export function RulesTab({
  t,
  data,
  subscription
}: {
  t: Words
  data: Status
  subscription: (pool: string) => string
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

      <Box border radius="md" background="card" padding="sm">
        <Stack gap="xs">
          <Text weight="semibold" size="sm">
            {t.scoresTitle}
          </Text>
          <Text size="sm">{t.scoresExplain}</Text>
          <Row gap="sm" wrap>
            <Link href="https://arena.ai">Arena</Link>
            <Link href="https://epoch.ai/benchmarks">Epoch AI</Link>
            <Link href="https://artificialanalysis.ai">Artificial Analysis</Link>
          </Row>
        </Stack>
      </Box>
    </Stack>
  )
}
