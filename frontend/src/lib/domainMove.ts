/**
 * Moving the app to a new domain (`SA_PUBLIC_URL` on the server). A browser keeps saved data per
 * domain, so on the new one a device would start empty: no resume code, no followed children (the
 * names a parent gave them exist only on the device), no settings. The old domain keeps serving this
 * same app; opened there, the app goes to the same page on the public URL and takes the device's
 * saved data along in the address fragment (`#moved=…`), which browsers never send to a server.
 * There it is taken in before anything reads saved data (main.ts imports this module first) and
 * dropped from the address.
 *
 * Saved data is never replaced: what this device already keeps on the new domain stays, as a shared
 * resume link never switches a device's learner without asking. And a device takes data in only
 * once, so a learner forgotten on the new domain doesn't come back through an old bookmark.
 * The admin login does not move: an admin logs in again.
 */
import { codeKind } from './codes'

/** The saved data that moves (localStorage keys; `parent` and `prefs` are persisted Pinia stores). */
const MOVED_KEYS = [
  'sa_resume_code',
  'parent',
  'prefs',
  'sa_goal_day',
  'sa_hidden_continue',
  'sa_reading_anchor',
] as const
const FRAGMENT_KEY = 'moved'
/** When this device took in data from an old domain. */
const MOVED_HERE_KEY = 'sa_moved_here'

/** On an old domain: this page on the public URL, carrying this device's saved data. Null when the
 *  app already runs on the public URL. */
export function movedAddress(publicUrl: string): string | null {
  const target = new URL(publicUrl)
  if (target.origin === window.location.origin) return null
  target.pathname = window.location.pathname
  target.search = window.location.search
  const data: Record<string, string> = {}
  for (const key of MOVED_KEYS) {
    const value = localStorage.getItem(key)
    if (value !== null) data[key] = value
  }
  target.hash = new URLSearchParams({ [FRAGMENT_KEY]: JSON.stringify(data) }).toString()
  return target.href
}

/** On the public URL: take in the data an old domain sent along, then drop it from the address. */
export function takeInMovedData(): void {
  const raw = new URLSearchParams(window.location.hash.slice(1)).get(FRAGMENT_KEY)
  if (raw === null) return
  const address = new URL(window.location.href)
  address.hash = ''
  window.history.replaceState(window.history.state, '', address)
  if (localStorage.getItem(MOVED_HERE_KEY) !== null) return

  // The fragment is untrusted (anyone can send a link): only the keys above, as text, and a resume
  // code that is one. The stores ignore saved data they can't read, as they always have.
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    data = null
  }
  const valid =
    typeof data === 'object' &&
    data !== null &&
    MOVED_KEYS.every((key) => {
      const value = (data as Record<string, unknown>)[key]
      if (value === undefined) return true
      if (typeof value !== 'string') return false
      return key !== 'sa_resume_code' || codeKind(value) === 'resume'
    })
  if (!valid) {
    console.warn('Ignored saved data moved from an old domain: it is not what the app sends.')
    return
  }
  const moved = data as Partial<Record<(typeof MOVED_KEYS)[number], string>>
  for (const key of MOVED_KEYS) {
    const value = moved[key]
    if (value !== undefined && localStorage.getItem(key) === null) localStorage.setItem(key, value)
  }
  localStorage.setItem(MOVED_HERE_KEY, new Date().toISOString())
}

takeInMovedData()
