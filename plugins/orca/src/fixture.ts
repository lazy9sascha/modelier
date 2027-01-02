// Fictional data for the tests and for `orca plugin check`. Orca never loads this file.

/** The object that `modelier status --json` writes. */
export const output = {
  schema: 1,
  time: '2030-01-01T00:00:00Z',
  pools: [
    {
      pool: 'bistro',
      source: 'orca',
      grade: 'GREEN',
      expiring: false,
      pace: 'ON_PACE',
      unmetered: false,
      reason: '5h 8%, weekly 17%',
      windows: [{ window: 'weekly', used_pct: 17.0, resets_at: '2030-01-06T00:00:00Z' }]
    }
  ],
  cells: [
    {
      tier: 'standard',
      domain: 'coding',
      warnings: [],
      primary: {
        route: 'bistro/petit',
        agent: 'bistro-cli',
        model: 'bistro-petit',
        effort: 'high',
        vendor: 'bistro',
        pool: 'bistro',
        grade: 'GREEN',
        score: 15.2,
        blind: false,
        overflow: false,
        reason: '5h 8%, weekly 17%'
      },
      alternatives: [] as unknown[],
      rejected: [
        {
          route: 'cafe/grand',
          agent: 'cafe-cli',
          model: 'cafe-grand',
          reason: 'pool_RED'
        }
      ]
    }
  ],
  usage_problems: [] as unknown[],
  rules: {
    amber: 60,
    red: 85,
    daily_pct: 14.3,
    expiring_hours: 16,
    expiring_max_pct: 98,
    quiet_hours: [0, 8],
    timezone: 'Asia/Seoul',
    mode: 'warn'
  }
}

const lead = (route: string, model: string, grade: string) => ({
  route,
  agent: 'bistro-cli',
  model,
  effort: 'high',
  vendor: 'bistro',
  pool: 'bistro',
  grade,
  emergency: false,
  reason: 'weekly 17%'
})

/** The object that `modelier leader --json` writes. */
export const leaderOutput = {
  schema: 1,
  current: { route: null, grade: null, action: null, reason: null },
  next: lead('bistro/chef', 'bistro-grand', 'GREEN'),
  alternatives: [lead('cellar/sommelier', 'cellar-reserve', 'AMBER')],
  rejected: [] as unknown[],
  usage_problems: [] as unknown[]
}

/** The object that `modelier choices --json` writes. */
export const choicesOutput = {
  schema: 1,
  action: 'show',
  file: 'choices.json',
  priority: 'balance',
  pins: [] as unknown[],
  avoid: [] as unknown[],
  limits: [] as unknown[],
  notes: [] as unknown[]
}
