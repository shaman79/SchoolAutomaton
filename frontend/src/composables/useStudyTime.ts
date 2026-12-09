/**
 * Counts the time a learner actively spends on a lesson, test or review round — while the page is
 * visible and they touched, typed or scrolled within the last IDLE_MS (a tab left open counts
 * nothing) — and sends it (POST /profiles/me/study-time) about every FLUSH_SECONDS, when the page is
 * hidden and when the screen is left. It is the parent overview's "time spent learning".
 */
import { onBeforeUnmount, onMounted, toValue, type MaybeRefOrGetter } from 'vue'

import { api, getResumeCode } from '@/lib/api'
import { ApiError, NETWORK_ERROR_STATUS } from '@/lib/apiError'
import type { StudyKind } from '@/types/session'

const TICK_MS = 5_000
const IDLE_MS = 120_000
const FLUSH_SECONDS = 30
/** The server takes at most this much per call; time that couldn't be sent waits up to this much. */
const MAX_PENDING_SECONDS = 120
const INPUT_EVENTS = ['pointerdown', 'keydown', 'wheel', 'scroll', 'touchstart'] as const

/** `requestId`: the lesson's / test's session (request) id — null for a review round. */
export function useStudyTime(kind: StudyKind, requestId: MaybeRefOrGetter<string | null>): void {
  let pending = 0
  let lastInput = Date.now()
  let timer: ReturnType<typeof setInterval> | null = null

  function onInput(): void {
    lastInput = Date.now()
  }

  function tick(): void {
    if (document.visibilityState !== 'visible' || Date.now() - lastInput > IDLE_MS) return
    pending = Math.min(MAX_PENDING_SECONDS, pending + TICK_MS / 1000)
    if (pending >= FLUSH_SECONDS) void flush(false)
  }

  async function flush(leaving: boolean): Promise<void> {
    const id = kind === 'review' ? null : toValue(requestId)
    const seconds = Math.round(pending)
    if (seconds < 1 || !getResumeCode() || (kind !== 'review' && !id)) return
    pending = 0
    try {
      await api.recordStudyTime({ kind, request_id: id, seconds }, leaving)
    } catch (e) {
      // Not delivered (offline, server trouble): send it with the next batch. A 4xx (e.g. this
      // lesson isn't one the learner opened) would only be refused again, so that time is dropped.
      const status = e instanceof ApiError ? e.status : NETWORK_ERROR_STATUS
      if (status === NETWORK_ERROR_STATUS || status >= 500) {
        pending = Math.min(MAX_PENDING_SECONDS, pending + seconds)
      }
    }
  }

  // Hidden is also the last event a closing or navigated-away page reliably gets: send it then.
  function onVisibility(): void {
    if (document.visibilityState === 'hidden') void flush(true)
    else onInput() // coming back to the page is using it
  }

  // On the document (the page's own scroll reaches it too; capture catches inner scroll boxes).
  onMounted(() => {
    for (const name of INPUT_EVENTS) document.addEventListener(name, onInput, { passive: true, capture: true })
    document.addEventListener('visibilitychange', onVisibility)
    timer = setInterval(tick, TICK_MS)
  })
  onBeforeUnmount(() => {
    for (const name of INPUT_EVENTS) document.removeEventListener(name, onInput, { capture: true })
    document.removeEventListener('visibilitychange', onVisibility)
    if (timer) clearInterval(timer)
    void flush(true)
  })
}
