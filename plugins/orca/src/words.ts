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
  effort: 'Effort ',
  notUsed: 'Not used: ',
  noRoute: 'No route is available.',
  noCoding: 'This level has no model for coding.',
  noTasks: 'No tasks.',
  details: 'Details',
  hideDetails: 'Hide details',
  tasks: 'Tasks',
  domain: 'Domain',
  /** The domain `*`. */
  other: 'other',
  noRouteShort: 'no route',
  selected: 'Selected',
  alternatives: 'Alternatives',
  rejected: 'Rejected',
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
  left: (percent: number): string => `${percent}% left`,
  resets: ['resets ', ''] as [string, string],
  windows: { '5h': '5-hour', weekly: 'Weekly', monthly: 'Monthly' },

  pinsGroup: 'Preferred models',
  avoidGroup: 'Do not use',
  limitsGroup: 'Limits',
  notesGroup: 'Notes',
  addChoice: 'Add setting',
  choiceType: 'Type',
  choiceTypes: { pin: 'Prefer', avoid: 'Do not use', limit: 'Limit' },
  model: 'Model',
  tier: 'Tier',
  allTiers: 'All tiers',
  pool: 'Pool',
  window: 'Window',
  limitPct: 'Stop at (%)',
  add: 'Add',
  remove: 'Remove',
  confirmRemove: 'Confirm',
  choiceFailed: 'Could not update settings.',
  invalidPct: 'Enter a percentage from 1 to 100.',
  noChoicesData: 'Settings are not available.',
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
  gradeFrom: (percent: number): string => `from ${percent}%`,
  gradeAbove: (percent: number): string => `above ${percent}%`,
  dailyShare: (percent: number): string => `Daily share: up to ${percent}% a day`,
  expiringRule: (hours: number, maxPct: number): string =>
    `Resets soon: ${hours}h or less left, up to ${maxPct}% used`,
  expiringHoursOnly: (hours: number): string => `Resets soon: ${hours}h or less left`,
  expiringMaxOnly: (maxPct: number): string => `Resets soon: up to ${maxPct}% used`,
  quietHoursNone: 'Hours not counted: none',
  quietHoursRange: (range: string, tz?: string): string =>
    `Hours not counted: ${range}${tz ? ` (${tz})` : ''}`,
  modeBlock: 'Full quota: refuses to start an agent.',
  modeWarn: 'Full quota: warns only.',
  selectionTitle: 'How a model is selected',
  selectionSteps: [
    '1. The order in your policy.',
    '2. The quota left and your priority.',
    '3. Your settings. A full or unknown quota is not selected.'
  ] as [string, string, string],
  scoresTitle: 'Where the scores come from',
  scoresExplain: ['', ' and ', ' use them to propose the order.'] as [string, string, string],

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
  noData: '데이터가 없습니다.',
  read: ['', ' 읽음'],
  oldData: ['이전 데이터, ', ' 읽음'],
  readAgain: '다시 읽기',
  noAnswer: '플러그인 작업자가 응답하지 않았습니다',
  pressAgain: '"다시 읽기"를 누르세요.',
  readFailed: '읽기 실패',
  error: ({ kind, value, cause }) => {
    if (kind === 'not_found') return 'modelier 명령을 찾지 못했습니다.'
    if (kind === 'not_runnable') return 'Orca가 modelier 명령을 실행할 수 없습니다.'
    if (kind === 'timeout') return `modelier가 ${value}초 안에 응답하지 않았습니다.`
    if (kind === 'failed') {
      return value === undefined
        ? 'modelier가 중단되었습니다.'
        : `modelier가 중단되었습니다. 종료 코드: ${value}`
    }
    if (cause === 'too_much') return 'modelier가 너무 많은 데이터를 보냈습니다.'
    if (cause === 'unknown_schema') return '이 플러그인이 모르는 데이터 형식입니다.'
    return 'modelier의 데이터가 올바르지 않습니다.'
  },
  install: '설치하려면 modelier 저장소 복사본에서 다음 명령을 실행하세요:',
  findPath: 'Orca의 PATH는 터미널보다 짧을 수 있습니다. 전체 경로를 찾으려면 실행하세요:',
  setPath: '이 플러그인의 "modelier command" 설정에 전체 경로를 넣으세요.',
  seeCause: '원인을 보려면 터미널에서 "modelier status"를 실행하세요.',
  usageProblems: '사용량 문제',
  problems: {
    too_old: '사용량 정보가 너무 오래되었습니다.',
    bad_value: '사용량 데이터가 올바르지 않습니다.',
    unavailable: '지금 사용량을 못 가져왔습니다. 잠시 뒤 다시 읽어 보세요.',
    missing: 'Orca에 읽은 값이 없습니다.',
    command_failed: '사용량 명령이 실패했습니다.'
  },
  noDataYet: '아직 데이터가 없습니다',

  sections: '구분',
  models: '배정',
  usage: '사용량',
  settings: '설정',
  rules: '기준',
  priority: '우선순위',
  priorities: {
    performance: { label: '성능', description: '가장 좋은 모델 먼저' },
    balance: { label: '균형', description: '모델과 남은 사용량을 함께 봅니다' },
    saving: { label: '절약', description: '무료 모델 먼저' }
  },
  priorityFailed: '우선순위를 바꾸지 못했습니다.',

  leader: '리더',
  noLeader: '지금 쓸 수 있는 리더가 없습니다.',
  nextLeader: '다음 순서: ',
  tiers: { frontier: '어려운 일', standard: '보통 일', fast: '빠른 일', trivial: '아주 간단한 일' },
  effort: '추론 강도 ',
  notUsed: '제외: ',
  noRoute: '쓸 수 있는 모델이 없습니다.',
  noCoding: '이 단계에는 코딩용 모델이 없습니다.',
  noTasks: '작업이 없습니다.',
  details: '자세히',
  hideDetails: '접기',
  tasks: '작업',
  domain: '분야',
  other: '그 밖',
  noRouteShort: '경로 없음',
  selected: '선택됨',
  alternatives: '대안',
  rejected: '제외됨',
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
  noPools: '서비스가 없습니다.',
  noLimit: '제한 없음',
  unknown: '모름',
  left: (percent) => `${percent}% 남음`,
  resets: ['리셋 ', ''],
  windows: { '5h': '5시간', weekly: '주간', monthly: '월간' },

  pinsGroup: '선호 모델',
  avoidGroup: '쓰지 않을 모델',
  limitsGroup: '사용 한도',
  notesGroup: '메모',
  addChoice: '설정 추가',
  choiceType: '종류',
  choiceTypes: { pin: '선호', avoid: '제외', limit: '한도' },
  model: '모델',
  tier: '단계',
  allTiers: '모든 단계',
  pool: '서비스',
  window: '기간',
  limitPct: '멈출 비율 (%)',
  add: '추가',
  remove: '삭제',
  confirmRemove: '삭제 확인',
  choiceFailed: '설정을 바꾸지 못했습니다.',
  invalidPct: '1부터 100 사이의 숫자를 입력하세요.',
  noChoicesData: '설정 정보를 불러오지 못했습니다.',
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
  gradeFrom: (percent) => `${percent}%부터`,
  gradeAbove: (percent) => `${percent}% 초과`,
  dailyShare: (percent) => `하루 기준: 하루 ${percent}% 이하`,
  expiringRule: (hours, maxPct) =>
    `곧 리셋: ${hours}시간 이하 남았을 때 ${maxPct}%까지 사용`,
  expiringHoursOnly: (hours) => `곧 리셋: ${hours}시간 이하 남음`,
  expiringMaxOnly: (maxPct) => `곧 리셋: ${maxPct}%까지 사용`,
  quietHoursNone: '세지 않는 시간: 없음',
  quietHoursRange: (range, tz) => `세지 않는 시간: ${range}${tz ? ` (${tz})` : ''}`,
  modeBlock: '한도가 차면: 시작을 막습니다.',
  modeWarn: '한도가 차면: 알림만 주고 막지 않습니다.',
  selectionTitle: '모델을 고르는 순서',
  selectionSteps: [
    '1. 정해 둔 순서를 먼저 봅니다.',
    '2. 남은 사용량과 우선순위를 봅니다.',
    '3. 내 설정을 따릅니다. 한도가 찼거나 모르면 고르지 않습니다.'
  ],
  scoresTitle: '점수 출처',
  scoresExplain: ['', '와 ', '이 이 점수로 순서를 제안합니다.'],

  why: (reason, pool = asIs) => {
    if (reason === 'pool_RED') return '한도에 걸렸습니다.'
    if (reason === 'pool_UNKNOWN') return '한도 상태를 알 수 없습니다.'
    if (reason === 'excluded_vendor') return '제외한 공급사입니다.'
    if (reason === 'overflow_not_permitted') {
      return '한도에 걸렸고, 유료 추가 사용은 허용되지 않습니다.'
    }
    if (reason.startsWith('vetoed_by_')) {
      return `${pool(after(reason, 'vetoed_by_'))} 한도에 걸려서 막혔습니다.`
    }
    if (reason.startsWith('limited_by_')) {
      return `${pool(after(reason, 'limited_by_'))} 한도의 제한을 받습니다.`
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
export const windowText = (t: Words, window: string): string => pick(t.windows, window)
export const problemText = (t: Words, reason: string): string => pick(t.problems, reason)
export const tierText = (t: Words, tier: string): string => pick(t.tiers, tier)
export const sourceText = (t: Words, source: string | null): string =>
  source === null ? t.sourceNone : pick(t.sources, source)
