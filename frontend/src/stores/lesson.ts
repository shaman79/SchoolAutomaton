/**
 * Loads and holds the current lesson for the LessonReader.
 *
 * Progressive generation with PREFETCH: only section 0 is built up front; the rest are generated on
 * demand. To make "Continue" feel instant we pre-generate exactly ONE section ahead of what the
 * learner has revealed — so by the time they advance, the next part is usually already built.
 *
 * `revealedUpTo` is the reveal boundary the learner controls (separate from a section's gen_status):
 * a prefetched-but-not-yet-revealed section is held back until the learner advances, preserving the
 * paced, one-part-at-a-time reading flow.
 *
 * Images never block a part: a section's visuals arrive as `pending` placeholders and we poll the
 * section until each finishes generating, swapping them in incrementally.
 *
 * RESUME: the server remembers each learner's reveal boundary and already holds every graded answer,
 * so load() restores both — after a refresh, a break, or on another device with the same resume code
 * the learner is back on the part they were reading, with their answered questions still answered.
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

import { announceBadges } from '@/components/gamification/announceBadges'
import { api } from '@/lib/api'
import type { SubmittedValue } from '@/types/question'
import type { GradeResult, Lesson, LessonProgress, LessonSection } from '@/types/session'

import { useSessionStore } from './session'

const POLL_INTERVAL_MS = 2500
// A detailed diagram takes up to ~90 s on the server (SA_PER_VISUAL_TIMEOUT_S); keep watching a bit longer.
const POLL_DEADLINE_MS = 180_000

export const useLessonStore = defineStore('lesson', () => {
  const lesson = ref<Lesson | null>(null)
  // The learning session (request id) this lesson was opened under — sent with every call so the
  // server lets this reader in (see api.ts `session`).
  const learningSession = ref<string | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  // The highest section ordinal the learner has chosen to reveal (section 0 is shown on load).
  const revealedUpTo = ref(0)
  // The ordinal of a MANUAL reveal currently awaiting generation (drives the visible spinner). null
  // when the next part was already prefetched (so advancing is instant).
  const generatingOrdinal = ref<number | null>(null)
  const failedOrdinal = ref<number | null>(null)
  // Per-item grade results (keyed by ItemPublic.id) — feedback comes only from the grading endpoint,
  // or from the server replaying answers the learner already had graded.
  const feedbackByItem = ref<Record<number, GradeResult>>({})
  // What the learner had submitted, per item id, for replayed answers (so a restored question shows
  // their answer again, not just the verdict).
  const submittedByItem = ref<Record<number, SubmittedValue>>({})
  // True when load() restored earlier progress in this lesson (the view greets + repositions).
  const resumed = ref(false)
  /** The learner is done with this lesson: every part revealed, or they marked it finished. */
  const finished = ref(false)

  // Dedupe concurrent fetches of the same section (a silent prefetch vs a manual reveal).
  const inflight = new Map<number, Promise<LessonSection>>()
  // Bumped on every load()/reset(); a slow prefetch from a previous lesson checks this before
  // splicing, so its (stale) result can't land in the newly-loaded lesson (both share the same
  // 12-section skeleton, so an ordinal match would otherwise overwrite the wrong section's content).
  let loadEpoch = 0
  // Active image-poll timers keyed by ordinal, so pending placeholders fill in incrementally.
  const pollTimers = new Map<number, ReturnType<typeof setTimeout>>()
  const pollDeadlines = new Map<number, number>()

  function _sorted(): LessonSection[] {
    return lesson.value ? [...lesson.value.sections].sort((a, b) => a.ordinal - b.ordinal) : []
  }
  function _lastOrdinal(): number {
    const s = _sorted()
    return s.length ? s[s.length - 1].ordinal : 0
  }
  function _byOrdinal(ordinal: number): LessonSection | undefined {
    return lesson.value?.sections.find((s) => s.ordinal === ordinal)
  }
  function _isReady(s: LessonSection | undefined): boolean {
    return !!s && (s.gen_status ?? 'ready') === 'ready'
  }
  function _hasPendingAssets(s: LessonSection | undefined): boolean {
    return !!s && s.assets.some((a) => a.status === 'pending')
  }

  function _spliceSection(section: LessonSection) {
    if (!lesson.value) return
    const sections = lesson.value.sections
    const idx = sections.findIndex((s) => s.ordinal === section.ordinal)
    if (idx >= 0) sections[idx] = section
    else sections.push(section)
  }

  function _stopPoll(ordinal: number) {
    const t = pollTimers.get(ordinal)
    if (t) clearTimeout(t)
    pollTimers.delete(ordinal)
    pollDeadlines.delete(ordinal)
  }

  /** Poll a revealed section while it still has pending image placeholders; swap them in as they
   *  finish. Gives up after a deadline so a stuck/failed image falls back to its alt text. */
  function pollSectionAssets(ordinal: number): void {
    if (!lesson.value) return
    if (!_hasPendingAssets(_byOrdinal(ordinal))) {
      _stopPoll(ordinal)
      return
    }
    if (pollTimers.has(ordinal)) return // already polling
    if (!pollDeadlines.has(ordinal)) pollDeadlines.set(ordinal, Date.now() + POLL_DEADLINE_MS)

    const tick = async () => {
      pollTimers.delete(ordinal)
      const lessonId = lesson.value?.id
      if (lessonId == null) return
      try {
        _spliceSection(await api.getSection(lessonId, ordinal, learningSession.value))
      } catch {
        /* transient — retry until the deadline */
      }
      const expired = Date.now() >= (pollDeadlines.get(ordinal) ?? 0)
      if (_hasPendingAssets(_byOrdinal(ordinal)) && !expired) {
        pollTimers.set(ordinal, setTimeout(tick, POLL_INTERVAL_MS))
      } else {
        _stopPoll(ordinal)
      }
    }
    pollTimers.set(ordinal, setTimeout(tick, POLL_INTERVAL_MS))
  }

  function stopPolls(): void {
    pollTimers.forEach((t) => clearTimeout(t))
    pollTimers.clear()
    pollDeadlines.clear()
  }

  /** Refresh a section ONCE right away, then keep polling if images are still pending. Used on reveal
   *  because a prefetched section may carry stale 'pending' placeholders whose images already finished
   *  — this swaps them in immediately instead of after the first poll interval. */
  async function refreshSectionNow(ordinal: number): Promise<void> {
    const lessonId = lesson.value?.id
    if (lessonId == null) return
    try {
      _spliceSection(await api.getSection(lessonId, ordinal, learningSession.value))
    } catch {
      /* transient — pollSectionAssets will keep trying */
    }
    pollSectionAssets(ordinal)
  }

  /** Core single-flight fetch shared by the silent prefetch and the manual reveal. The server
   *  endpoint is idempotent + per-lesson locked, so a prefetch and a click for the same ordinal never
   *  double-spend; here we additionally dedupe so they await the SAME request. */
  function fetchSection(ordinal: number): Promise<LessonSection> {
    const existing = inflight.get(ordinal)
    if (existing) return existing
    if (!lesson.value) return Promise.reject(new Error('No lesson loaded'))
    const lessonId = lesson.value.id
    const epoch = loadEpoch
    const p: Promise<LessonSection> = api
      .generateSection(lessonId, ordinal, learningSession.value)
      .then((section) => {
        if (epoch === loadEpoch) _spliceSection(section) // ignore a result from a superseded load
        return section
      })
      .finally(() => {
        if (inflight.get(ordinal) === p) inflight.delete(ordinal) // don't clobber a newer entry
      })
    inflight.set(ordinal, p)
    return p
  }

  /** Silently pre-generate ONE section ahead of the reveal boundary, so the next "Continue" is
   *  instant. No-op if there is no next section, it is already ready, or already in flight. */
  function prefetchNext(): void {
    if (!lesson.value) return
    const next = revealedUpTo.value + 1
    if (next > _lastOrdinal()) return
    if (_isReady(_byOrdinal(next)) || inflight.has(next)) return
    // Silent: a manual reveal is what surfaces errors + the spinner.
    void fetchSection(next).catch(() => {})
  }

  /** Put the learner back where they were: answered questions answered, parts revealed up to their
   *  saved boundary (never across a part that isn't built yet). */
  function _restore(progress: LessonProgress): void {
    const feedback: Record<number, GradeResult> = {}
    const submitted: Record<number, SubmittedValue> = {}
    for (const a of progress.answers) {
      feedback[a.item_id] = a.result
      submitted[a.item_id] = a.submitted_value
    }
    feedbackByItem.value = feedback
    submittedByItem.value = submitted
    let upTo = 0
    for (const s of _sorted()) {
      if (s.ordinal > progress.revealed_up_to || !_isReady(s)) break
      upTo = s.ordinal
    }
    revealedUpTo.value = upTo
    resumed.value = upTo > 0 || progress.answers.length > 0
    finished.value = progress.completed
  }

  /** The learner is done with this lesson before its last part (knows it, did it on paper). */
  async function markFinished(): Promise<void> {
    const lessonId = lesson.value?.id
    if (lessonId == null) return
    await api.finishLesson(lessonId, learningSession.value)
    if (lesson.value?.id === lessonId) finished.value = true
  }

  /** Tell the server how far the learner has revealed, so they can resume here. Best-effort: the
   *  server never resumes behind a part the learner answered a question in anyway. A finished part
   *  counts toward today's streak; the reply carries it for the header. */
  function _saveBoundary(): void {
    const lessonId = lesson.value?.id
    if (lessonId == null) return
    // The streak and badges are the learner's, not the lesson's: still show them if the learner has
    // moved on to another lesson meanwhile (a badge is reported only once) — but never to another
    // learner who took over this device.
    const session = useSessionStore()
    const learner = session.resumeCode
    void api
      .syncLessonProgress(lessonId, revealedUpTo.value, learningSession.value)
      .then((progress) => {
        if (session.resumeCode !== learner) return
        session.applyStreak(progress?.streak)
        announceBadges(progress?.new_badges) // e.g. back after a break: awarded, and told, once
      })
      .catch(() => {})
  }

  async function load(id: number, sessionId: string | null = null): Promise<void> {
    reset() // also clears a previously-open lesson, so it never flashes while this one loads
    learningSession.value = sessionId
    loading.value = true
    const epoch = loadEpoch
    try {
      // The progress call doubles as "the learner is here now" (it reports 0, which never moves the
      // boundary back). Restoring is best-effort: without a profile, or offline, the lesson still
      // opens from the top.
      const [loaded, progress] = await Promise.all([
        api.getLesson(id, sessionId),
        api.syncLessonProgress(id, 0, sessionId).catch(() => null),
      ])
      if (epoch !== loadEpoch) return // superseded by a newer load()/reset()
      lesson.value = loaded
      if (progress) _restore(progress)
      // Every revealed part is on screen (part 0 always is); fill their images as they arrive.
      for (const s of _sorted()) if (s.ordinal <= revealedUpTo.value) pollSectionAssets(s.ordinal)
      prefetchNext() // build the next part in the background
    } catch (e) {
      if (epoch !== loadEpoch) return
      error.value = e instanceof Error ? e.message : 'Could not load lesson'
      throw e
    } finally {
      if (epoch === loadEpoch) loading.value = false
    }
  }

  /** Record the grade for a lesson-embedded practice question the learner just answered. */
  function recordAnswer(itemId: number, result: GradeResult): void {
    feedbackByItem.value = { ...feedbackByItem.value, [itemId]: result }
  }

  /** Reveal the next part (the "Continue" action). Instant when it was prefetched; otherwise shows a
   *  spinner while it generates. Afterwards, pre-generate the following part (one ahead). */
  async function revealNext(): Promise<void> {
    if (!lesson.value) return
    const next = revealedUpTo.value + 1
    if (next > _lastOrdinal()) return
    failedOrdinal.value = null

    if (!_isReady(_byOrdinal(next))) {
      generatingOrdinal.value = next
      try {
        await fetchSection(next) // dedupes with any in-flight prefetch
      } catch {
        failedOrdinal.value = next
        generatingOrdinal.value = null
        return
      }
      generatingOrdinal.value = null
    }

    revealedUpTo.value = next
    _saveBoundary()
    // If the just-revealed part has image placeholders, refresh once now (a prefetched section may
    // hold stale 'pending' assets whose images already finished), then keep polling for the rest.
    if (_byOrdinal(next)?.assets.some((a) => a.status === 'pending')) {
      void refreshSectionNow(next)
    }
    prefetchNext() // keep one ahead
  }

  /** Wipe lesson state on a learner-identity switch (shared-device privacy). */
  function reset(): void {
    lesson.value = null
    loading.value = false
    error.value = null
    revealedUpTo.value = 0
    generatingOrdinal.value = null
    failedOrdinal.value = null
    feedbackByItem.value = {}
    submittedByItem.value = {}
    resumed.value = false
    finished.value = false
    learningSession.value = null
    loadEpoch += 1 // supersede any in-flight load/prefetch (same 12-section skeleton across lessons)
    inflight.clear()
    stopPolls()
  }

  return {
    lesson,
    loading,
    error,
    revealedUpTo,
    generatingOrdinal,
    failedOrdinal,
    feedbackByItem,
    submittedByItem,
    resumed,
    finished,
    load,
    markFinished,
    recordAnswer,
    revealNext,
    prefetchNext,
    pollSectionAssets,
    stopPolls,
    reset,
  }
})
