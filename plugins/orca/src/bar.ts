// The status bar item for one cell. It only shows what modelier said.
import type { Cell, State, Status } from './protocol.ts'

export const BAR_ITEM = 'cell'
const TIER = 'standard'
const DOMAIN = 'coding'

/** True if a grade or a rejection reason in the data says that a pool of this cell is RED. */
function hasRedPool(cell: Cell, data: Status): boolean {
  const red = (pool: string) => data.pools.some((p) => p.pool === pool && p.grade === 'RED')
  return (
    [cell.primary, ...cell.alternatives].some((route) => route?.grade === 'RED') ||
    cell.rejected.some(
      ({ reason }) =>
        reason === 'pool_RED' ||
        reason === 'overflow_not_permitted' ||
        reason.startsWith('vetoed_by_') ||
        (reason.startsWith('limited_by_') && red(reason.slice('limited_by_'.length)))
    )
  )
}

function cut(value: string, max: number): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value
}

export function barItem(state: State): { text: string; tone: 'neutral' | 'warning'; tooltip: string } {
  const { data, error } = state
  const name = `${TIER}/${DOMAIN}`
  if (!data) {
    return {
      text: error ? 'modelier: error' : 'modelier',
      tone: error ? 'warning' : 'neutral',
      tooltip: cut(`modelier: ${error?.message ?? 'reading.'} Press to read again.`, 256)
    }
  }
  const cell = data.cells.find((c) => c.tier === TIER && c.domain === DOMAIN)
  const primary = cell?.primary ?? null
  const effort = primary?.effort ? `, effort ${primary.effort}` : ''
  const selected = primary ? `${primary.model}${effort}` : 'no route'
  const stale = error ? ' The last read failed.' : ''
  return {
    text: cut(primary?.model ?? 'No route', 64),
    tone: !cell || !primary || hasRedPool(cell, data) ? 'warning' : 'neutral',
    tooltip: cut(`modelier ${name}: ${selected}.${stale} Press to read again.`, 256)
  }
}
