// All text of the panel, in English and Korean. The status bar uses the English `why`.
// `ko` has the type of `en`, so the type check finds a missing translation. A code of modelier
// that is not in a table shows as it is.
import type { ReadError } from './protocol.ts'

function pick<T extends Record<string, string>>(table: T, code: string): string {
  return Object.hasOwn(table, code) ? table[code] : code
}

/** The pool in `vetoed_by_<pool>` or `limited_by_<pool>`. */
const after = (reason: string, prefix: string) => reason.slice(prefix.length)
/** The status bar shows a pool ID as it is. */
const asIs = (pool: string): string => pool

const en = {
  reading: 'Reading…',
  noData: 'No data.',
  /** The text before and after a time. */
  read: ['Read ', ''] as [string, string],
  oldData: ['Old data, read ', ''] as [string, string],
  readAgain: 'Read again',
  noAnswer: 'The plugin worker did not answer',
  pressAgain: 'Press "Read again".',
  readFailed: 'Read failed',
  error: (error: ReadError): string => error.message,
  install: 'To install it, run this in a copy of the modelier repository:',
  findPath: 'Orca can have a shorter PATH than your terminal. To find the full path, run:',
  setPath: 'Put the full path in this plugin\'s setting "modelier command".',
  seeCause: 'To see the cause, run "modelier status" in a terminal.',
  usageProblems: 'Usage problems',
  problems: {
    too_old: 'The quota reading is too old.',
    bad_value: 'The quota data is not valid.',
    unavailable: 'Orca could not get this quota now. Read again in a few minutes.',
    missing: 'Orca has no reading.',
    command_failed: 'The quota command failed.'
  },
  noDataYet: 'No data yet',

  sections: 'Sections',
  models: 'Models',
  usage: 'Usage',
  settings: 'Settings',
  rules: 'Rules',
  priority: 'Priority',
  priorities: {
    performance: { label: 'Performance', description: 'The best model first' },
    balance: { label: 'Balance', description: 'The model and the quota left count together' },
    saving: { label: 'Saving', description: 'Free models first' }
  },
  priorityFailed: 'Could not change the priority.',

  leader: 'Leader',
  noLeader: 'No leader is available.',
  nextLeader: 'Next: ',
  tiers: { frontier: 'Hard', standard: 'Normal', fast: 'Quick', trivial: 'Tiny' },
  domains: {
    coding: 'Coding',
    agentic: 'Agentic',
    reasoning: 'Reasoning',
    planning: 'Planning',
    review: 'Review',
    writing: 'Writing',
    knowledge: 'Knowledge',
    korean: 'Korean',
    visual: 'Visual',
    classification: 'Classification',
    general: 'General',
    '*': 'Other'
  },
  effort: 'Effort ',
  notUsed: 'Not used: ',
  noRoute: 'No route is available.',
  noCoding: 'This level has no model for coding.',
  noTasks: 'No tasks.',
  details: 'Details',
  hideDetails: 'Hide details',
  tasks: 'Tasks',
  domain: 'Domain',
  noRouteShort: 'no route',
  alternatives: 'If blocked',
  rejected: 'Skipped',
  none: 'None.',
  free: 'free',

  grades: {
    GREEN: 'Plenty',
    AMBER: 'Go easy',
    RED: 'Stop',
    DEGRADED: 'Problem',
    UNKNOWN: 'Unknown'
  },
  useSoon: 'Use soon',
  resetsSoon: 'Resets soon',
  noPools: 'No pools.',
  noLimit: 'No limit',
  unknown: 'unknown',
  noReading: 'no reading',
  blind: 'without reading',
  resetPending: 'reset pending',
  overDailyPace: 'over daily pace',
  readingTooOld: 'reading too old',
  usedSuffix: ' used',
  left: (percent: number): string => `${percent}% left`,
  resets: ['resets ', ''] as [string, string],
  windows: {
    '5h': '5-hour',
    weekly: 'Weekly',
    monthly: 'Monthly',
    session: 'Session',
    chat: 'Chat',
    completions: 'Completions'
  },
  hoursWindow: (hours: string): string => `${hours}-hour`,

  pinsGroup: 'Preferred models',
  avoidGroup: 'Do not use',
  limitsGroup: 'Limits',
  notesGroup: 'Notes',
  noChoicesYet: 'No settings yet. Add one below.',
  addChoice: 'Add setting',
  choiceType: 'Type',
  choiceTypes: { pin: 'Prefer', avoid: 'Do not use', limit: 'Set limit' },
  model: 'Model',
  tier: 'For task level',
  allTiers: 'All tasks',
  pool: 'Pool',
  window: 'Window',
  limitPct: 'Stop at (%)',
  add: 'Add',
  replace: 'Replace',
  alreadyExists: 'Already saved.',
  multipleLimits: 'Multiple limits exist for this window. Delete one first.',
  remove: 'Remove',
  confirmRemove: 'Confirm',
  choiceFailed: 'Could not update settings.',
  choicesReadFailed: 'Could not read settings. Showing the last saved values.',
  invalidPct: 'Enter a percentage from 1 to 100.',
  noChoicesData: 'Could not read settings.',
  warningsTitle: 'Setting notices',
  warningNoLeader: 'No leader is left.',
  warningNoRoute: (tasks: string): string => `No model is left for: ${tasks}`,
  warningNoQuota: 'This pool has no quota in your policy, so the limit has no effect.',
  warningWindowUnchecked:
    'The window name was not checked. A pool without a reading for this window is not available.',
  warningEffortUnchecked: 'The effort was not checked.',
  vendor: 'Vendor',
  stopAt: (percent: number): string => `Stop at ${percent}%`,

  sourcesTitle: 'Where the quota comes from',
  sources: {
    orca: 'Orca',
    program: 'Your program',
    openrouter: 'OpenRouter API',
    deepseek: 'DeepSeek API'
  },
  sourceNone: 'No limit or no reading',
  gradesTitle: 'What the grades mean',
  gradeBelow: (percent: number): string => `below ${percent}%`,
  gradeRange: (low: number, high: number): string =>
    high >= 100 ? `${low}% to below 100%` : `${low}%–${high}%`,
  gradeFrom: (percent: number): string => `from ${percent}%`,
  gradeAbove: (percent: number): string => (percent >= 100 ? 'from 100%' : `above ${percent}%`),
  paceEarlyAmber: 'Heavy use for the time left moves a pool to "Go easy" sooner.',
  dailyShare: (percent: number): string =>
    `Daily share: up to ${percent}% of weekly quota. Going over lowers priority (except Performance).`,
  expiringRule: (hours: number, maxPct: number): string =>
    maxPct >= 100
      ? `Resets soon: weekly limit stays available below 100% with ${hours}h or less left.`
      : `Resets soon: weekly limit stays available up to ${maxPct}% with ${hours}h or less left.`,
  expiringHoursOnly: (hours: number): string =>
    `Resets soon: weekly limit is preferred with ${hours}h or less left.`,
  expiringMaxOnly: (maxPct: number): string =>
    maxPct >= 100
      ? 'Resets soon: weekly limit stays available below 100%.'
      : `Resets soon: weekly limit stays available up to ${maxPct}%.`,
  quietHoursNone: 'Hours not counted: none',
  quietHoursRange: (range: string, tz?: string): string =>
    `Hours not counted: ${range}${tz ? ` (${tz})` : ''}`,
  modeBlock: 'In Claude Code, starting with a full-quota model is blocked.',
  modeWarn: 'In Claude Code, starting with a full-quota model shows a warning only.',
  selectionTitle: 'How a model is selected',
  selectionSteps: [
    '1. The order in your policy.',
    '2. The quota left and your priority.',
    '3. Your settings. Full or unknown pools are usually skipped.'
  ] as [string, string, string],
  scoresTitle: 'Model scores and sources',
  scoresExplain: 'These scores are a reference, and your policy sets the order of the models.',
  readingScores: 'Reading scores…',
  scoresFailed: 'Could not read scores.',
  tryAgain: 'Try again',
  scoresUpdateModelier: 'Update modelier to see benchmark scores.',
  noPublicScore: (models: string): string => `No score found: ${models}`,
  scoreLegend: 'Code and Work are Arena scores. AA is the Artificial Analysis coding index.',
  scoreValue: (value: number, rank: number): string => `${value} (#${rank})`,
  scoreCode: (score: string): string => `Code ${score}`,
  scoreOther: (work: string, epoch: string, aa: string): string =>
    `Work ${work} · Epoch ${epoch} · AA ${aa}`,

  /** Why a route is rejected. `pool` gives the name of a pool. */
  why: (reason: string, pool: (id: string) => string = asIs): string => {
    if (reason === 'pool_RED') return 'The pool is RED.'
    if (reason === 'pool_UNKNOWN') return 'The pool is UNKNOWN.'
    if (reason === 'excluded_vendor') return 'The vendor is excluded.'
    if (reason === 'overflow_not_permitted') {
      return 'The pool is RED, and paid extra use is not permitted.'
    }
    if (reason.startsWith('vetoed_by_')) {
      return `Pool ${pool(after(reason, 'vetoed_by_'))} is RED and blocks it.`
    }
    if (reason.startsWith('limited_by_')) {
      return `Pool ${pool(after(reason, 'limited_by_'))} limits it.`
    }
    return reason
  }
}

export type Words = typeof en

const ko: Words = {
  reading: '읽는 중…',
  noData: '데이터가 없어요.',
  read: ['', ' 읽음'],
  oldData: ['이전 데이터, ', ' 읽음'],
  readAgain: '다시 읽기',
  noAnswer: '플러그인 작업자가 응답하지 않았어요',
  pressAgain: '"다시 읽기"를 눌러 주세요.',
  readFailed: '읽기 실패',
  error: ({ kind, value, cause }) => {
    if (kind === 'not_found') return 'modelier 명령을 찾지 못했어요.'
    if (kind === 'not_runnable') return 'Orca가 modelier 명령을 실행할 수 없어요.'
    if (kind === 'timeout') return `modelier가 ${value}초 안에 응답하지 않았어요.`
    if (kind === 'failed') {
      return value === undefined
        ? 'modelier가 멈췄어요.'
        : `modelier가 멈췄어요. 종료 코드: ${value}`
    }
    if (cause === 'too_much') return 'modelier가 너무 많은 데이터를 보냈어요.'
    if (cause === 'unknown_schema') return '이 플러그인이 모르는 데이터 형식이에요.'
    return 'modelier의 데이터가 올바르지 않아요.'
  },
  install: '설치하려면 modelier 저장소 복사본에서 다음 명령을 실행하세요:',
  findPath: 'Orca의 PATH는 터미널보다 짧을 수 있어요. 전체 경로를 찾으려면 실행하세요:',
  setPath: '이 플러그인의 "modelier command" 설정에 전체 경로를 넣으세요.',
  seeCause: '원인을 보려면 터미널에서 "modelier status"를 실행하세요.',
  usageProblems: '사용량 문제',
  problems: {
    too_old: '사용량 정보가 너무 오래됐어요.',
    bad_value: '사용량 데이터가 올바르지 않아요.',
    unavailable: '지금 사용량을 못 가져왔어요. 잠시 뒤 다시 읽어 보세요.',
    missing: 'Orca에 읽은 값이 없어요.',
    command_failed: '사용량 명령이 실패했어요.'
  },
  noDataYet: '아직 데이터가 없어요',

  sections: '구분',
  models: '배정',
  usage: '사용량',
  settings: '설정',
  rules: '기준',
  priority: '우선순위',
  priorities: {
    performance: { label: '성능', description: '가장 좋은 모델 먼저' },
    balance: { label: '균형', description: '모델과 남은 사용량을 함께 봐요' },
    saving: { label: '절약', description: '무료 모델 먼저' }
  },
  priorityFailed: '우선순위를 바꾸지 못했어요.',

  leader: '리더',
  noLeader: '지금 쓸 수 있는 리더가 없어요.',
  nextLeader: '다음 순서: ',
  tiers: { frontier: '어려운 일', standard: '보통 일', fast: '빠른 일', trivial: '간단한 일' },
  domains: {
    coding: '코딩',
    agentic: '에이전트 작업',
    reasoning: '추론',
    planning: '계획',
    review: '검토',
    writing: '글쓰기',
    knowledge: '지식',
    korean: '한국어',
    visual: '이미지',
    classification: '분류',
    general: '일반',
    '*': '그 밖'
  },
  effort: '추론 강도 ',
  notUsed: '제외: ',
  noRoute: '쓸 수 있는 모델이 없어요.',
  noCoding: '이 단계에는 코딩용 모델이 없어요.',
  noTasks: '작업이 없어요.',
  details: '자세히',
  hideDetails: '접기',
  tasks: '작업',
  domain: '일 종류',
  noRouteShort: '모델 없음',
  alternatives: '막히면',
  rejected: '빠진 모델',
  none: '없음',
  free: '무료',

  grades: {
    GREEN: '여유',
    AMBER: '아껴 쓰기',
    RED: '멈춤',
    DEGRADED: '문제 있음',
    UNKNOWN: '모름'
  },
  useSoon: '곧 리셋, 먼저 쓰기',
  resetsSoon: '곧 리셋',
  noPools: '서비스가 없어요.',
  noLimit: '제한 없음',
  unknown: '모름',
  noReading: '읽은 값 없음',
  blind: '읽지 않고 사용',
  resetPending: '리셋 중',
  overDailyPace: '하루 양 넘음',
  readingTooOld: '오래된 값',
  usedSuffix: ' 사용',
  left: (percent) => `${percent}% 남음`,
  resets: ['리셋 ', ''],
  windows: {
    '5h': '5시간',
    weekly: '주간',
    monthly: '월간',
    session: '세션',
    chat: '채팅',
    completions: '자동 완성'
  },
  hoursWindow: (hours) => `${hours}시간`,

  pinsGroup: '먼저 쓸 모델',
  avoidGroup: '안 쓸 모델',
  limitsGroup: '한도',
  notesGroup: '메모',
  noChoicesYet: '아직 정한 게 없어요. 아래에서 추가하세요.',
  addChoice: '설정 추가',
  choiceType: '종류',
  choiceTypes: { pin: '먼저 쓰기', avoid: '안 쓰기', limit: '한도 정하기' },
  model: '모델',
  tier: '어떤 일에',
  allTiers: '모든 일',
  pool: '서비스',
  window: '기간',
  limitPct: '멈출 비율 (%)',
  add: '추가',
  replace: '바꾸기',
  alreadyExists: '이미 있어요.',
  multipleLimits: '이 기간에 한도가 여러 개 있어요. 먼저 하나를 삭제하세요.',
  remove: '삭제',
  confirmRemove: '삭제 확인',
  choiceFailed: '설정을 바꾸지 못했어요.',
  choicesReadFailed: '설정을 새로 읽지 못했어요. 마지막으로 읽은 값을 보여 줘요.',
  invalidPct: '1부터 100 사이의 숫자를 입력하세요.',
  noChoicesData: '설정을 읽지 못했어요.',
  warningsTitle: '설정 안내',
  warningNoLeader: '남은 리더가 없어요.',
  warningNoRoute: (tasks) => `이 일에 쓸 모델이 없어요: ${tasks}`,
  warningNoQuota: '이 서비스에 한도 설정이 없어서 이 한도는 적용되지 않아요.',
  warningWindowUnchecked:
    '기간 이름은 확인하지 않았어요. 기간 읽은 값이 없으면 서비스를 쓸 수 없어요.',
  warningEffortUnchecked: '추론 강도는 확인하지 않았어요.',
  vendor: '공급사',
  stopAt: (percent) => `${percent}%에서 멈춤`,

  sourcesTitle: '사용량을 가져오는 곳',
  sources: {
    orca: 'Orca',
    program: '설정한 프로그램',
    openrouter: 'OpenRouter API',
    deepseek: 'DeepSeek API'
  },
  sourceNone: '제한 없음 또는 읽은 값 없음',
  gradesTitle: '상태 기준',
  gradeBelow: (percent) => `${percent}% 미만`,
  gradeRange: (low, high) => (high >= 100 ? `${low}%부터 100% 미만` : `${low}%~${high}%`),
  gradeFrom: (percent) => `${percent}%부터`,
  gradeAbove: (percent) => (percent >= 100 ? '100%부터' : `${percent}% 초과`),
  paceEarlyAmber: '남은 기간에 비해 많이 썼으면 더 일찍 "아껴 쓰기"가 돼요.',
  dailyShare: (percent) =>
    `하루에 쓸 양: 주간 한도의 ${percent}%까지. 넘으면 순서가 밀려요 ("성능" 빼고).`,
  expiringRule: (hours, maxPct) =>
    maxPct >= 100
      ? `곧 리셋: 주간 한도가 ${hours}시간 이하 남았으면 100% 미만까지 쓸 수 있어요.`
      : `곧 리셋: 주간 한도가 ${hours}시간 이하 남았으면 ${maxPct}%까지 쓸 수 있어요.`,
  expiringHoursOnly: (hours) => `곧 리셋: 주간 한도가 ${hours}시간 이하 남았을 때 먼저 써요.`,
  expiringMaxOnly: (maxPct) =>
    maxPct >= 100
      ? '곧 리셋: 주간 한도는 100% 미만까지 쓸 수 있어요.'
      : `곧 리셋: 주간 한도는 ${maxPct}%까지 쓸 수 있어요.`,
  quietHoursNone: '세지 않는 시간: 없어요',
  quietHoursRange: (range, tz) => `세지 않는 시간: ${range}${tz ? ` (${tz})` : ''}`,
  modeBlock: 'Claude Code에서 한도가 찬 모델로 시작하면 막아요.',
  modeWarn: 'Claude Code에서 한도가 찬 모델로 시작하면 알려만 줘요.',
  selectionTitle: '모델을 고르는 순서',
  selectionSteps: [
    '1. 정해 둔 순서를 먼저 봐요.',
    '2. 남은 사용량과 우선순위를 봐요.',
    '3. 내 설정을 따라요. 한도가 찼거나 사용량을 모르면 보통 고르지 않아요.'
  ],
  scoresTitle: '모델 점수와 출처',
  scoresExplain: '이 점수는 참고용이고, 모델 순서는 정책이 정해요.',
  readingScores: '점수를 읽는 중이에요…',
  scoresFailed: '점수를 읽지 못했어요.',
  tryAgain: '다시 시도',
  scoresUpdateModelier: '점수를 보려면 modelier를 업데이트하세요.',
  noPublicScore: (models: string): string => `점수를 못 찾은 모델: ${models}`,
  scoreLegend: '코딩과 업무는 Arena 점수, AA는 Artificial Analysis 코딩 점수예요.',
  scoreValue: (value: number, rank: number): string => `${value} (${rank}위)`,
  scoreCode: (score: string): string => `코딩 ${score}`,
  scoreOther: (work: string, epoch: string, aa: string): string =>
    `업무 ${work} · Epoch ${epoch} · AA ${aa}`,

  why: (reason, pool = asIs) => {
    if (reason === 'pool_RED') return '한도에 걸렸어요.'
    if (reason === 'pool_UNKNOWN') return '한도 상태를 알 수 없어요.'
    if (reason === 'excluded_vendor') return '제외한 공급사예요.'
    if (reason === 'overflow_not_permitted') {
      return '한도에 걸렸고, 유료 추가 사용은 허용되지 않아요.'
    }
    if (reason.startsWith('vetoed_by_')) {
      return `${pool(after(reason, 'vetoed_by_'))} 한도에 걸려서 막혔어요.`
    }
    if (reason.startsWith('limited_by_')) {
      return `${pool(after(reason, 'limited_by_'))} 한도의 제한을 받아요.`
    }
    return reason
  }
}

/** The text for one locale of Orca: Korean for `ko` and `ko-*`, or else English. */
export function words(locale: string): Words {
  return /^ko(-|$)/i.test(locale) ? ko : en
}

export const why = en.why

export const gradeText = (t: Words, grade: string): string => pick(t.grades, grade)
export const problemText = (t: Words, reason: string): string => pick(t.problems, reason)
export const tierText = (t: Words, tier: string): string => pick(t.tiers, tier)
export const domainText = (t: Words, domain: string): string => pick(t.domains, domain)
export const sourceText = (t: Words, source: string | null): string =>
  source === null ? t.sourceNone : pick(t.sources, source)

export function windowText(t: Words, window: string): string {
  if (Object.hasOwn(t.windows, window)) return t.windows[window as keyof typeof t.windows]
  const hours = /^(\d+)h$/.exec(window)
  if (hours) return t.hoursWindow(hours[1])
  return window
}

export function warningText(t: Words, warning: string): string {
  if (warning === 'no leader is left') return t.warningNoLeader
  if (warning === 'the policy has no quota for this pool, so the limit has no effect') {
    return t.warningNoQuota
  }
  if (
    warning ===
    'the window name was not checked; a pool without a reading of its window is not available'
  ) {
    return t.warningWindowUnchecked
  }
  if (warning === 'the effort was not checked') return t.warningEffortUnchecked
  const prefix = 'no route is left for: '
  if (warning.startsWith(prefix)) {
    const tasks = warning
      .slice(prefix.length)
      .split(', ')
      .map((pair) => {
        const slash = pair.indexOf('/')
        if (slash === -1) return pair
        return `${tierText(t, pair.slice(0, slash))} · ${domainText(t, pair.slice(slash + 1))}`
      })
      .join(', ')
    return t.warningNoRoute(tasks)
  }
  return warning
}

const WINDOW_ITEM = /^([A-Za-z0-9 _-]+?) ([\d.]+%|unknown|reset pending)(.*)$/

function formatReasonItem(t: Words, item: string): { text: string; isPct: boolean } {
  if (item === 'unmetered') return { text: t.noLimit, isPct: false }
  if (item === 'no reading') return { text: t.noReading, isPct: false }
  if (item === 'blind') return { text: t.blind, isPct: false }
  if (item === 'over daily pace') return { text: t.overDailyPace, isPct: false }
  if (item === 'reading too old') return { text: t.readingTooOld, isPct: false }
  const match = WINDOW_ITEM.exec(item)
  if (!match) return { text: item, isPct: false }
  const [, win, amount, rest] = match
  const label = windowText(t, win)
  const suffix = rest.trim()
  const extra =
    suffix === 'expiring'
      ? ` (${t.resetsSoon})`
      : suffix === 'AMBER by pace'
        ? ` (${t.overDailyPace})`
        : suffix.startsWith('RED by limit ')
          ? ` (${t.stopAt(Number(suffix.slice('RED by limit '.length, -1)))})`
          : suffix
            ? ` ${suffix}`
            : ''
  if (amount === 'unknown') return { text: `${label} ${t.unknown}${extra}`, isPct: false }
  if (amount === 'reset pending') return { text: `${label} ${t.resetPending}${extra}`, isPct: false }
  return { text: `${label} ${amount}${extra}`, isPct: true }
}

function formatPoolReason(t: Words, body: string): string {
  const parts = body.split(', ').map((part) => formatReasonItem(t, part))
  if (parts.length === 0) return body
  const lastPct = parts.reduce((last, part, index) => (part.isPct ? index : last), -1)
  if (lastPct !== -1) parts[lastPct].text += t.usedSuffix
  return parts.map((part) => part.text).join(', ')
}

/** Formats a route `reason` into readable words in the active language. */
export function formatReason(
  t: Words,
  reason: string,
  pool: (id: string) => string = asIs
): string {
  return reason
    .split('; ')
    .map((part, index) => {
      if (index === 0) return formatPoolReason(t, part)
      const colon = part.indexOf(': ')
      if (colon === -1) return formatPoolReason(t, part)
      const id = part.slice(0, colon)
      return `${pool(id)}: ${formatPoolReason(t, part.slice(colon + 2))}`
    })
    .join('; ')
}
