/** UI i18n. Ships en + cs (SPEC §4 #9); generated *content* is multilingual independently. */
import { createI18n } from 'vue-i18n'

import cs from './locales/cs.json'
import en from './locales/en.json'

export const SUPPORTED_LOCALES = ['en', 'cs'] as const
export type Locale = (typeof SUPPORTED_LOCALES)[number]

/**
 * Education-system locales (BCP-47). Distinct from the UI locale: these shape GENERATED content
 * (curriculum framework, spelling, units, grade naming) and the output language, while the UI itself
 * stays in one of SUPPORTED_LOCALES. The selected region's base language drives the UI locale.
 */
export const EDUCATION_LOCALES = ['en-US', 'en-GB', 'cs-CZ'] as const
export type EducationLocale = (typeof EDUCATION_LOCALES)[number]

/** The UI locale (en|cs) implied by an education locale (its base language), defaulting to 'en'. */
export function baseUiLocale(educationLocale: string | null | undefined): Locale {
  const base = (educationLocale || 'en').split('-')[0].toLowerCase()
  return (SUPPORTED_LOCALES as readonly string[]).includes(base) ? (base as Locale) : 'en'
}

/** Best-effort map a browser language tag (navigator.language) to a supported education locale. */
export function educationLocaleFromBrowser(tag: string | null | undefined): EducationLocale {
  const t = (tag || 'en').toLowerCase()
  if (t.startsWith('cs')) return 'cs-CZ'
  if (t === 'en-gb' || t.endsWith('-gb')) return 'en-GB'
  return 'en-US' // default English variant
}

/**
 * Czech plural forms: 1 → "den", 2-4 → "dny", 0 and 5+ → "dní". Messages list them in that order
 * ("{count} den | {count} dny | {count} dní"); a two-form message falls back to singular/plural.
 */
export function czechPluralRule(choice: number, choicesLength: number): number {
  const n = Math.abs(choice)
  if (choicesLength < 3) return n === 1 ? 0 : 1
  if (n === 1) return 0
  return n >= 2 && n <= 4 ? 1 : 2
}

/** Named date formats for `d(date, name)` (the admin console's timestamps). Without an entry `d()`
 *  returns an empty string. Shown in the viewer's own time zone. */
const LONG: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
}
const TIME: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' }
/** A short day ("3. 11." / "11/3") — when a task was given or done. */
const DAY: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'numeric' }
/** A day in the parent overview ("út 8. 12." / "Tue, 12/8"). */
const WEEKDAY_DAY: Intl.DateTimeFormatOptions = { weekday: 'short', day: 'numeric', month: 'numeric' }
/** Chart axis: a weekday ("P" / "M") and a month ("pro" / "Dec"). */
const WEEKDAY_NARROW: Intl.DateTimeFormatOptions = { weekday: 'narrow' }
const MONTH_SHORT: Intl.DateTimeFormatOptions = { month: 'short' }
/** A month in the year view ("prosinec 2026" / "December 2026"). */
const MONTH: Intl.DateTimeFormatOptions = { month: 'long', year: 'numeric' }

const DATE_FORMATS = {
  long: LONG,
  time: TIME,
  day: DAY,
  weekday_day: WEEKDAY_DAY,
  weekday_narrow: WEEKDAY_NARROW,
  month_short: MONTH_SHORT,
  month: MONTH,
}

export const i18n = createI18n({
  legacy: false,
  locale: 'en',
  fallbackLocale: 'en',
  messages: { en, cs },
  datetimeFormats: {
    en: DATE_FORMATS,
    cs: DATE_FORMATS,
  },
  pluralRules: { cs: czechPluralRule },
})

export function setLocale(locale: string): void {
  const l = (SUPPORTED_LOCALES as readonly string[]).includes(locale) ? locale : 'en'
  i18n.global.locale.value = l as Locale
  document.documentElement.lang = l
}
