/**
 * The two kinds of code a person may type: a learner's own resume code (8 characters, `K7QF-2M9X`,
 * learns as that child) and a parent code (10 characters, `ABCDE-FGHJK`, only follows them). They
 * differ in length on purpose, so a screen can tell which one it was given and say what to do with
 * the other one instead of answering "unknown code".
 */

export const RESUME_CODE_LEN = 8
export const PARENT_CODE_LEN = 10

/** Compare codes the way the server does (case, dashes/spaces and look-alike letters ignored). */
export function normalizeCode(code: string): string {
  return code
    .trim()
    .toUpperCase()
    .replace(/[\s-]/g, '')
    .replace(/[IL]/g, '1')
    .replace(/O/g, '0')
    .replace(/U/g, 'V')
}

export type CodeKind = 'resume' | 'parent' | 'unknown'

/** Which kind of code this looks like (by its length once normalized). */
export function codeKind(code: string): CodeKind {
  const n = normalizeCode(code)
  if (!/^[0-9A-Z]+$/.test(n)) return 'unknown'
  if (n.length === RESUME_CODE_LEN) return 'resume'
  if (n.length === PARENT_CODE_LEN) return 'parent'
  return 'unknown'
}

/** "abcdefghjk" -> "ABCDE-FGHJK" for display/storage; anything else is kept as typed (uppercased). */
export function formatParentCode(code: string): string {
  const n = normalizeCode(code)
  return n.length === PARENT_CODE_LEN ? `${n.slice(0, 5)}-${n.slice(5)}` : code.trim().toUpperCase()
}

// ------------------------------------------------------------------ typing a code (input mask)

/** The letters and digits of what was typed or pasted, upper-cased — from a shared link
 *  (`…/parent?code=ABCDE-FGHJK`) just its code. */
function codeChars(raw: string): string {
  const link = /[?&]code=([^&#\s]+)/i.exec(raw)
  let text = raw
  if (link) {
    try {
      text = decodeURIComponent(link[1])
    } catch {
      text = link[1]
    }
  }
  return text.toUpperCase().replace(/[^0-9A-Z]/g, '')
}

function group(chars: string, first: number): string {
  return chars.length > first ? `${chars.slice(0, first)}-${chars.slice(first)}` : chars
}

/** A parent code as it is typed: `abcdef` → `ABCDE-F`, at most `ABCDE-FGHJK`. */
export function maskParentCode(raw: string): string {
  return group(codeChars(raw).slice(0, PARENT_CODE_LEN), 5)
}

/** Either kind (the screen for a learner's code also recognises a parent code): `K7QF-2M9X` while it
 *  can still be a learner's code, `ABCDE-FGHJK` once it is longer. */
export function maskAnyCode(raw: string): string {
  const chars = codeChars(raw).slice(0, PARENT_CODE_LEN)
  return group(chars, chars.length > RESUME_CODE_LEN ? 5 : 4)
}

/** Run a mask over a code field as the person types (an `input` handler), keeping the caret after
 *  the same letter it was after — so a fix in the middle doesn't throw it to the end. Skipped while a
 *  phone keyboard is still composing; call it again on `compositionend`. Returns the field's value. */
export function applyCodeMask(event: Event, mask: (raw: string) => string): string {
  const el = event.target as HTMLInputElement
  if ((event as InputEvent).isComposing) return el.value
  const raw = el.value
  const masked = mask(raw)
  if (masked === raw) return raw
  const caret = el.selectionStart ?? raw.length
  const atEnd = caret >= raw.length
  const before = raw.slice(0, caret).replace(/[^0-9A-Za-z]/g, '').length
  el.value = masked
  let pos = masked.length
  if (!atEnd) {
    pos = 0
    for (let seen = 0; pos < masked.length && seen < before; pos++) if (masked[pos] !== '-') seen++
  }
  if (document.activeElement === el) el.setSelectionRange(pos, pos)
  return masked
}
