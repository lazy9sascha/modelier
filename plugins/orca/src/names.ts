// Readable names of models. A rule changes only an ID that it knows in full.

export const isFree = (id: string): boolean => /[-:]free$/.test(id)

const title = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1)

const RULES: [RegExp, (...parts: (string | undefined)[]) => string][] = [
  [
    // A longer number is a date, so it does not match.
    /^claude-(opus|sonnet|haiku|fable)-(\d{1,2})(?:-(\d{1,2}))?$/,
    (family, major, minor) =>
      `Claude ${title(family!)} ${minor === undefined ? major : `${major}.${minor}`}`
  ],
  [
    /^gpt-(\d{1,2}(?:\.\d{1,2})?)(?:-([a-z]+))?$/,
    (version, name) => `GPT-${version}${name ? ` ${title(name)}` : ''}`
  ]
]

/** The name without its provider prefix, in readable form if a rule is sure. */
function shortName(id: string): string {
  const bare = id.slice(id.lastIndexOf('/') + 1)
  // A badge says that a model is free, so a rule must not read `free` as a part of the name.
  if (!isFree(bare)) {
    for (const [pattern, name] of RULES) {
      const found = pattern.exec(bare)
      if (found) return name(...found.slice(1))
    }
  }
  return bare
}

/**
 * The name for each of `ids`. Two different IDs never have the same name: an ID shows in full if
 * its short name is also the name of a different ID.
 */
export function modelNames(ids: string[]): (id: string) => string {
  const names = new Map(ids.map((id) => [id, shortName(id)]))
  for (let changed = true; changed; ) {
    changed = false
    const count = new Map<string, number>()
    for (const name of names.values()) count.set(name, (count.get(name) ?? 0) + 1)
    for (const [id, name] of names) {
      if (name !== id && count.get(name)! > 1) {
        names.set(id, id)
        changed = true
      }
    }
  }
  return (id) => names.get(id) ?? id
}
