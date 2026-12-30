// The codes of modelier in plain English. An unknown code shows as it is.

/** Why a route is rejected. */
export function why(reason: string): string {
  const after = (prefix: string) => reason.slice(prefix.length)
  if (reason === 'pool_RED') return 'The pool is RED.'
  if (reason === 'pool_UNKNOWN') return 'The pool is UNKNOWN.'
  if (reason === 'excluded_vendor') return 'The vendor is excluded.'
  if (reason === 'overflow_not_permitted') {
    return 'The pool is RED, and paid extra use is not permitted.'
  }
  if (reason.startsWith('vetoed_by_')) return `Pool ${after('vetoed_by_')} is RED and blocks it.`
  if (reason.startsWith('limited_by_')) return `Pool ${after('limited_by_')} limits it.`
  return reason
}

const PROBLEMS = new Map([
  ['too_old', 'The quota reading is too old.'],
  ['bad_value', 'The quota data is not valid.'],
  ['unavailable', 'Orca cannot read this quota.'],
  ['missing', 'Orca has no reading.'],
  ['command_failed', 'The quota command failed.']
])

/** Why modelier could not use a quota reading. */
export function problemText(reason: string): string {
  return PROBLEMS.get(reason) ?? reason
}
