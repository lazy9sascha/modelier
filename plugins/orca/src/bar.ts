// The status bar item for one cell. It only shows what modelier said.
import type { Cell, Rejected, State, Status } from './protocol.ts'
import { why } from './words.ts'

export const BAR_ITEM = 'cell'
const TIER = 'standard'
const DOMAIN = 'coding'

/** The cell that `standard/coding` uses: its own, or the fallback `standard/*` without it. */
function codingCell(data: Status): Cell | undefined {
  const find = (domain: string) => data.cells.find((c) => c.tier === TIER && c.domain === domain)
  return find(DOMAIN) ?? find('*')
}

/** Why the item is a warning, or null. A RED pool shows in a grade or in a rejection reason. */
function warning(cell: Cell | undefined, data: Status): string | null {
  if (!cell) return 'The policy has no cell for this task.'
  const said = ({ route, reason }: Rejected) => `${route}: ${why(reason)}`
  if (!cell.primary) {
    const first = cell.rejected[0]
    return first ? `No route is available. ${said(first)}` : 'No route is available.'
  }
  const selected = [cell.primary, ...cell.alternatives].find((route) => route.grade === 'RED')
  if (selected) return `${selected.route}: The pool is RED.`
  const red = (pool: string) => data.pools.some((p) => p.pool === pool && p.grade === 'RED')
  for (const item of cell.rejected) {
    const { reason } = item
    if (reason === 'pool_RED' || reason === 'overflow_not_permitted') return said(item)
    if (reason.startsWith('vetoed_by_')) return said(item)
    const limit = reason.startsWith('limited_by_') ? reason.slice('limited_by_'.length) : null
    if (limit !== null && red(limit)) return `${item.route}: Pool ${limit} is RED and limits it.`
  }
  return null
}

function cut(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value
}

export function barItem(state: State): { text: string; tone: 'neutral' | 'warning'; tooltip: string } {
  const { data, error } = state
  if (!data) {
    return {
      text: error ? 'modelier: error' : 'modelier',
      tone: error ? 'warning' : 'neutral',
      tooltip: cut(`modelier: ${error?.message ?? 'reading.'} Press to read again.`, 256)
    }
  }
  const cell = codingCell(data)
  // The cell that the data has, so the fallback shows as `standard/*`.
  const name = `${TIER}/${cell?.domain ?? DOMAIN}`
  const primary = cell?.primary ?? null
  const effort = primary?.effort ? `, effort ${primary.effort}` : ''
  const selected = primary ? `${primary.model}${effort}` : 'no route'
  // First what a person must know, so a long model name cannot cut it off.
  const stale = error ? 'Old data: the last read failed. ' : ''
  const reason = warning(cell, data)
  const said = reason ? ` ${reason}` : ''
  return {
    text: cut(primary?.model ?? 'No route', 64),
    tone: reason ? 'warning' : 'neutral',
    // The cell comes before each name, which can be long.
    tooltip: cut(`${stale}modelier ${name}.${said} Model: ${selected}. Press to read again.`, 256)
  }
}
