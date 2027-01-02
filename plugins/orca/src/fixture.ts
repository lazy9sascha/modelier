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

/** The object that `modelier score --json` writes. */
export const scoresOutput = {
  schema: 1,
  kind: 'scores',
  scored_at: '2030-01-01T00:00:00Z',
  versions_checked: false,
  sources: {
    arena: {
      url: 'https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset',
      license: 'CC BY 4.0',
      credit: 'Arena (LMArena)',
      fetched_at: '2030-01-01T00:00:00Z'
    },
    epoch: {
      url: 'https://epoch.ai/data/benchmark_data.zip',
      license: 'CC BY 4.0',
      credit: 'Epoch AI, Capabilities & benchmarking',
      fetched_at: '2030-01-01T00:00:00Z'
    },
    openrouter: {
      url: 'https://openrouter.ai/api/v1/models',
      license: 'Artificial Analysis terms, credit required',
      credit: 'Artificial Analysis (https://artificialanalysis.ai) through OpenRouter',
      fetched_at: '2030-01-01T00:00:00Z'
    }
  },
  models: [
    {
      agent: 'bistro-cli',
      model: 'bistro-grand',
      status: 'rated',
      matches: {
        arena: { status: 'rated', candidates: [] as string[] },
        epoch: { status: 'rated', candidates: [] as string[] },
        openrouter: { status: 'rated', candidates: [] as string[] }
      },
      scores: [
        {
          source: 'arena',
          name: 'Bistro Grand',
          effort: 'high',
          metric: 'capability',
          category: 'code',
          value: 1350.4,
          low: 1340,
          high: 1360,
          rank: 1,
          published: '2030-01-01',
          cost_usd: null
        },
        {
          source: 'arena',
          name: 'Bistro Grand',
          effort: 'high',
          metric: 'capability',
          category: 'work',
          value: 1290.2,
          low: 1280,
          high: 1300,
          rank: 2,
          published: '2030-01-01',
          cost_usd: null
        },
        {
          source: 'arena',
          name: 'Bistro Grand',
          effort: 'low',
          metric: 'capability',
          category: 'code',
          value: 1210.0,
          low: 1200,
          high: 1220,
          rank: 12,
          published: '2030-01-01',
          cost_usd: null
        },
        {
          source: 'epoch',
          name: 'Bistro Grand',
          effort: null,
          metric: 'capabilities_index',
          category: 'overall',
          value: 81.24,
          low: 78,
          high: 84,
          rank: 3,
          published: null,
          cost_usd: null
        },
        {
          source: 'openrouter',
          name: 'bistro-grand',
          effort: null,
          metric: 'coding_agent_index',
          category: 'code',
          value: 61,
          low: null,
          high: null,
          rank: 1,
          published: null,
          cost_usd: null
        }
      ]
    },
    {
      agent: 'bistro-cli',
      model: 'bistro-petit',
      status: 'rated',
      matches: {
        arena: { status: 'unrated', candidates: [] as string[] },
        epoch: { status: 'rated', candidates: [] as string[] },
        openrouter: { status: 'unrated', candidates: [] as string[] }
      },
      scores: [
        {
          source: 'epoch',
          name: 'Bistro Petit',
          effort: null,
          metric: 'capabilities_index',
          category: 'overall',
          value: 74.0,
          low: 70,
          high: 78,
          rank: 10,
          published: null,
          cost_usd: null
        }
      ]
    },
    {
      agent: 'cafe-cli',
      model: 'cafe-grand',
      status: 'unrated',
      matches: {
        arena: { status: 'unrated', candidates: [] as string[] },
        epoch: { status: 'unrated', candidates: [] as string[] },
        openrouter: { status: 'unrated', candidates: [] as string[] }
      },
      scores: [] as unknown[]
    }
  ]
}
