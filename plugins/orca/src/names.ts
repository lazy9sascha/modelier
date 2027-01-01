// Readable names of models and of services. A model rule changes only an ID that it knows in full.

const FREE = /[-:]free$/

const title = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1)

const VERSION = String.raw`(\d{1,2}(?:\.\d{1,2})?)`
const form = (source: string): RegExp => new RegExp(`^${source.replace('#', VERSION)}$`)

const RULES: [RegExp, (...parts: (string | undefined)[]) => string][] = [
  [
    // A longer number is a date, so it does not match.
    /^claude-(opus|sonnet|haiku|fable)-(\d{1,2})(?:-(\d{1,2}))?$/,
    (family, major, minor) =>
      `Claude ${title(family!)} ${minor === undefined ? major : `${major}.${minor}`}`
  ],
  [form('gpt-#(?:-([a-z]+))?'), (v, name) => `GPT-${v}${name ? ` ${title(name)}` : ''}`],
  [form('gemini-#-([a-z]+)'), (v, name) => `Gemini ${v} ${title(name!)}`],
  [
    /^gemini-pro-orchestrator(?:-(neon|argon))?$/,
    (name) => `Gemini Pro Orchestrator${name ? ` (${title(name)})` : ''}`
  ],
  [form('grok-#'), (v) => `Grok ${v}`],
  [form('deepseek-v#-([a-z]+)'), (v, name) => `DeepSeek V${v} ${title(name!)}`],
  [form('glm-#(?:-([a-z]+))?'), (v, name) => `GLM ${v}${name ? ` ${title(name)}` : ''}`],
  [form('step-#'), (v) => `Step ${v}`],
  [/^hy4-flash$/, () => 'HY4 Flash']
]

function readable(bare: string): string {
  for (const [pattern, name] of RULES) {
    const found = pattern.exec(bare)
    if (found) return name(...found.slice(1))
  }
  return bare
}

export type Model = { model: string; agent: string }

const bareId = (id: string): string => id.slice(id.lastIndexOf('/') + 1).replace(FREE, '')

/** The ID in full. The ID `auto` says nothing without its agent. */
export function fullName({ model, agent }: Model): string {
  // Quotes keep an ID such as `auto (bistro-cli)` different from `auto` with its agent.
  if (/\s/.test(model)) return `"${model}"`
  return bareId(model) === 'auto' ? `${model} (${agent})` : model
}

/** The name without the provider prefix, and with `free` as a word after it. */
function shortName({ model, agent }: Model, free: string): string {
  const bare = bareId(model)
  if (!bare || /\s/.test(model)) return fullName({ model, agent })
  const name = bare === 'auto' ? `${bare} (${agent})` : readable(bare)
  return FREE.test(model) ? `${name} (${free})` : name
}

/**
 * The name for each of `models`. Two different models never have the same name: a model shows in
 * full if its short name is also the name of a different one. `free` is the word for a free model.
 */
export function modelNames(models: Model[], free: string): (model: Model) => string {
  const names = new Map(models.map((each) => [fullName(each), shortName(each, free)]))
  for (let changed = true; changed; ) {
    changed = false
    const count = new Map<string, number>()
    for (const name of names.values()) count.set(name, (count.get(name) ?? 0) + 1)
    for (const [full, name] of names) {
      if (name !== full && count.get(name)! > 1) {
        names.set(full, full)
        changed = true
      }
    }
  }
  return (model) => names.get(fullName(model)) ?? fullName(model)
}

const POOLS: Record<string, string> = {
  claude: 'Claude',
  codex: 'Codex',
  grok: 'Grok',
  copilot: 'Copilot',
  minimax: 'MiniMax',
  kimi: 'Kimi',
  antigravity: 'Antigravity',
  antigravity_gemini: 'Antigravity · Gemini',
  antigravity_3p: 'Antigravity · Claude/GPT',
  opencode_go: 'OpenCode Go',
  opencode_free: 'OpenCode Free'
}

/** An ID that is not in the table stays as it is. */
export const poolName = (id: string): string => (Object.hasOwn(POOLS, id) ? POOLS[id] : id)

/** The name for each of `ids`. Two different IDs never have the same name. */
export function poolNames(ids: string[]): (id: string) => string {
  const names = new Map([...new Set(ids)].map((id) => [id, poolName(id)]))
  const count = new Map<string, number>()
  for (const name of names.values()) count.set(name, (count.get(name) ?? 0) + 1)
  for (const [id, name] of names) if (count.get(name)! > 1) names.set(id, id)
  return (id) => names.get(id) ?? poolName(id)
}

/** The reason of a route: the first pool, then `; <pool>: <reason>` for each extra pool. */
export function reasonText(reason: string): string {
  return reason
    .split('; ')
    .map((part, index) =>
      index === 0 ? part : part.replace(/^([^:]+): /, (_, id: string) => `${poolName(id)}: `)
    )
    .join('; ')
}
