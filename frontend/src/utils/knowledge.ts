const supportedExtension = /\.(md|txt|pdf)$/i

/**
 * Produce a source_key that satisfies the API contract when a user selects a
 * file and leaves the identifier blank. Browser file names are often Chinese
 * (or contain punctuation), while source_key is intentionally an ASCII stable
 * identifier.
 */
export function suggestKnowledgeKey(filename: string): string {
  const basename = filename.split(/[\\/]/).pop() ?? filename
  const stem = basename.replace(supportedExtension, '')
  const candidate = stem
    .replace(/[^A-Za-z0-9/_.-]+/g, '-')
    .replace(/^[^A-Za-z0-9]+/, '')
    .replace(/[^A-Za-z0-9]+$/, '')
    .slice(0, 191)

  if (candidate && /^[A-Za-z0-9][A-Za-z0-9/_.-]*$/.test(candidate)) {
    return candidate
  }

  // A deterministic ASCII fallback keeps retries and repeated selection of
  // the same file predictable without putting the original file name in the
  // identifier.
  let hash = 2166136261
  for (const character of stem) {
    hash ^= character.codePointAt(0) ?? 0
    hash = Math.imul(hash, 16777619)
  }
  return `document-${(hash >>> 0).toString(36)}`
}
