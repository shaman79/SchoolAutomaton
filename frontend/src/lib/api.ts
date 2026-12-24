/**
 * Typed API client — the frontend's single seam to the backend (mirrors `app/api/v1`).
 * Injects the learner `X-Resume-Code` header; admin calls pass a bearer token explicitly.
 */

import type { AnswerEvent, ItemPublic } from '@/types/question'
import { ApiError, NETWORK_ERROR_STATUS, parseRetryAfter } from './apiError'
import type {
  AssignOutcome,
  Assignment,
  BakalariSchool,
  BakalariStatus,
  AttemptStart,
  Decision,
  GenerationErrorCode,
  GamificationSnapshot,
  GradeResult,
  LearningSessionSummary,
  Lesson,
  LessonProgress,
  LessonSection,
  Mode,
  ParentChildInfo,
  ParentCodeInfo,
  ParentMail,
  ParentSummary,
  ProfileCreateOut,
  ProfileEnvelope,
  ProfileSettings,
  Quiz,
  QuizReview,
  RequestStatus,
  SchoolSystem,
  SiteInfo,
  StudyKind,
} from '@/types/session'

const API_BASE = import.meta.env.VITE_API_BASE || '/api/v1'
const RESUME_KEY = 'sa_resume_code'

let resumeCode: string | null = localStorage.getItem(RESUME_KEY)

export function setResumeCode(code: string | null): void {
  resumeCode = code
  if (code) localStorage.setItem(RESUME_KEY, code)
  else localStorage.removeItem(RESUME_KEY)
}
export function getResumeCode(): string | null {
  return resumeCode
}

// The error type lives in its own module so the friendly-error mapper (lib/errors) keeps working
// when a test mocks this one.
export { ApiError, NETWORK_ERROR_STATUS, parseRetryAfter } from './apiError'

interface RequestOpts {
  method?: string
  body?: unknown
  bearer?: string
  signal?: AbortSignal
  /** The learning session (request id) a lesson/quiz call belongs to: it is what opens the content
   *  on the server — ids alone don't (they are sequential). Sent as `X-Learning-Session`. */
  session?: string | null
  /** A parent's call (`/parent/*`), with the parent code of the child it is about. Sent as
   *  `X-Parent-Code` INSTEAD of this device's own resume code: the two realms never mix. */
  parentCode?: string
  /** Let the request finish after the page is hidden or closed (a last small write, e.g. study time). */
  keepalive?: boolean
}

async function request<T>(path: string, opts: RequestOpts = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  if (opts.parentCode) headers['X-Parent-Code'] = opts.parentCode
  else if (resumeCode) headers['X-Resume-Code'] = resumeCode
  if (opts.bearer) headers['Authorization'] = `Bearer ${opts.bearer}`
  if (opts.session) headers['X-Learning-Session'] = opts.session

  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: opts.method ?? 'GET',
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
      keepalive: opts.keepalive,
    })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    // fetch only rejects when no HTTP answer arrived at all (offline, connection dropped, DNS…).
    throw new ApiError(NETWORK_ERROR_STATUS, 'Network request failed', 'network')
  }

  if (!res.ok) {
    let detail: unknown = undefined
    let code: string | undefined
    try {
      const data = await res.json()
      detail = data?.detail
      if (typeof data?.code === 'string') code = data.code
    } catch {
      /* non-JSON error (e.g. a proxy's HTML 502 page) */
    }
    // `message` is always a plain string (FastAPI's 422 `detail` is a list, which used to surface
    // as "[object Object]"). Views never show it anyway — they map the status via lib/errors.
    const message = typeof detail === 'string' ? detail : res.statusText || `HTTP ${res.status}`
    throw new ApiError(res.status, message, code, detail, parseRetryAfter(res.headers.get('Retry-After')))
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const api = {
  /** Where the app lives (`public_url`); null = wherever it is opened. */
  getSite: () => request<SiteInfo>('/site'),

  // ------------------------------------------------------------------------- profiles
  createProfile: (body: {
    locale?: string
    education_locale?: string | null
    school_year?: number | null
    age_band?: string
    display_name?: string
  }) => request<ProfileCreateOut>('/profiles', { method: 'POST', body }),

  resumeProfile: (code: string) =>
    request<ProfileEnvelope>('/profiles/resume', { method: 'POST', body: { resume_code: code } }),

  getMe: () => request<ProfileEnvelope>('/profiles/me'),

  updateSettings: (patch: Partial<ProfileSettings> & { display_name?: string }) =>
    request<ProfileSettings>('/profiles/me/settings', { method: 'PATCH', body: patch }),

  getGamification: () => request<GamificationSnapshot>('/profiles/me/gamification'),

  /** Parent overview of the last `days` days (7, 30, or 365 = the last 12 months): time spent, what was
   *  worked on, tasks, level/streak/badges, practised topics judged in words. */
  getSummary: (days = 7) => request<ParentSummary>(`/profiles/me/summary?days=${days}`),

  /** Seconds just spent actively in a lesson / test (its request id) or a review round (none). */
  recordStudyTime: (body: { kind: StudyKind; request_id: string | null; seconds: number }, keepalive = false) =>
    request<void>('/profiles/me/study-time', { method: 'POST', body, keepalive }),

  getMyRequests: () => request<LearningSessionSummary[]>('/profiles/me/requests'),

  /** The unfinished lesson/quiz the learner was most recently in (with their position), or null. */
  getContinue: () => request<LearningSessionSummary | null>('/profiles/me/continue'),

  /** Ready lessons/quizzes to revisit or explore next. Seed with `requestId` (a just-finished
   *  session) for "more like this"; omit it on the home screen for the learner's recent sessions. */
  getRecommendations: (params: { requestId?: string; subject?: string; limit?: number } = {}) => {
    const qs = new URLSearchParams()
    if (params.requestId) qs.set('request_id', params.requestId)
    if (params.subject) qs.set('subject', params.subject)
    if (params.limit) qs.set('limit', String(params.limit))
    const q = qs.toString()
    return request<LearningSessionSummary[]>(`/profiles/me/recommendations${q ? `?${q}` : ''}`)
  },

  /** Tasks a parent gave this learner that aren't finished yet (home screen). */
  getMyAssignments: () => request<Assignment[]>('/profiles/me/assignments'),

  /** This learner's parent code (to show / share again), or null when there is none. */
  getParentCode: () => request<ParentCodeInfo | null>('/profiles/me/parent-code'),
  /** Make a parent code — replaces any earlier one, which stops working on parents' devices. */
  createParentCode: () => request<ParentCodeInfo>('/profiles/me/parent-code', { method: 'POST', body: {} }),
  /** Stop sharing: the parent code stops working. */
  deleteParentCode: () => request<void>('/profiles/me/parent-code', { method: 'DELETE' }),

  getTree: (subject?: string) =>
    request<unknown>(`/profiles/me/tree${subject ? `?subject=${encodeURIComponent(subject)}` : ''}`),

  // ------------------------------------------------------------------------- requests / generation
  /** `locale` is the learner's education-system setting (e.g. 'en-GB') — drives the curriculum +
   *  output language of the generated lesson/quiz. `schoolYear` is their class setting, used only
   *  when the prompt itself names no level. */
  submitPrompt: (prompt: string, locale?: string | null, schoolYear?: number | null) =>
    request<Decision>('/requests', {
      method: 'POST',
      body: { prompt, locale, school_year: schoolYear ?? null },
    }),

  /** Idempotent: an already queued/generating/ready request just reports its status. */
  startGeneration: (requestId: string) =>
    request<{ request_id: string; status: 'queued' | 'generating' | 'ready' }>(`/requests/${requestId}/generate`, {
      method: 'POST',
      body: {},
    }),

  getRequestStatus: (requestId: string) => request<RequestStatus>(`/requests/${requestId}`),

  // ------------------------------------------------------------------------- content
  // Lesson and quiz calls carry the learning session (the route's request id) that opens them.
  getLesson: (id: number, session?: string | null) => request<Lesson>(`/lessons/${id}`, { session }),

  /** Progressive generation: build (or fetch, if ready) one lesson section on demand. */
  generateSection: (lessonId: number, ordinal: number, session?: string | null) =>
    request<LessonSection>(`/lessons/${lessonId}/sections/${ordinal}/generate`, {
      method: 'POST',
      body: {},
      session,
    }),
  /** Fetch one section (incl. current visual statuses) — used to poll pending image placeholders. */
  getSection: (lessonId: number, ordinal: number, session?: string | null) =>
    request<LessonSection>(`/lessons/${lessonId}/sections/${ordinal}`, { session }),
  /** Report the learner's reveal boundary and get back their saved position + already-graded answers.
   *  Forward-only server-side, so calling it with 0 on open restores without moving anything back. */
  syncLessonProgress: (lessonId: number, revealedUpTo: number, session?: string | null) =>
    request<LessonProgress>(`/lessons/${lessonId}/progress`, {
      method: 'PUT',
      body: { revealed_up_to: revealedUpTo },
      session,
    }),
  /** The learner marks a lesson finished, however far they read. A test has no such call. */
  finishLesson: (lessonId: number, session?: string | null) =>
    request<void>(`/lessons/${lessonId}/finished`, { method: 'PUT', session }),
  getQuiz: (id: number, session?: string | null) => request<Quiz>(`/quizzes/${id}`, { session }),

  /** Starts an attempt — or resumes the learner's open one, replaying their position + answers. */
  startAttempt: (quizId: number, session?: string | null) =>
    request<AttemptStart>(`/quizzes/${quizId}/attempts`, { method: 'POST', body: {}, session }),

  /** Remember which question the learner moved to, so the attempt resumes there. */
  saveAttemptPosition: (attemptId: number, currentIndex: number) =>
    request<{ current_index: number }>(`/attempts/${attemptId}/position`, {
      method: 'PUT',
      body: { current_index: currentIndex },
    }),

  submitAnswer: (e: AnswerEvent & { attemptId?: number | null; session?: string | null }) =>
    request<GradeResult>('/answers', {
      method: 'POST',
      session: e.session,
      body: {
        item_id: e.questionId,
        attempt_id: e.attemptId ?? null,
        submitted_value: e.value,
        used_hint: e.usedHint,
        latency_ms: e.latencyMs,
      },
    }),

  completeAttempt: (attemptId: number) =>
    request<unknown>(`/attempts/${attemptId}/complete`, { method: 'POST', body: {} }),

  /** Reveal the learner's most recent attempt at a quiz for review (answers + explanations). */
  getQuizReview: (quizId: number) => request<QuizReview>(`/quizzes/${quizId}/review`),

  // ------------------------------------------------------------------------- review
  getDue: (limit?: number, subject?: string) => {
    const qs = new URLSearchParams()
    if (limit) qs.set('limit', String(limit))
    if (subject) qs.set('subject', subject)
    const q = qs.toString()
    return request<{ items: ItemPublic[]; composition: unknown }>(`/review/due${q ? `?${q}` : ''}`)
  },

  reviewItem: (itemId: number, body: { rating?: number; submitted_value?: unknown; used_hint?: boolean; latency_ms?: number }) =>
    request<GradeResult>(`/review/${itemId}`, { method: 'POST', body }),

  // ------------------------------------------------------------------------- parent's own device
  // Every call names the child by their parent code; 401 = the code no longer works.
  parentChild: (code: string) => request<ParentChildInfo>('/parent/child', { parentCode: code }),
  parentSummary: (code: string, days = 7) =>
    request<ParentSummary>(`/parent/summary?days=${days}`, { parentCode: code }),
  parentAssignments: (code: string) => request<Assignment[]>('/parent/assignments', { parentCode: code }),
  /** Give a task: the text is sanitized like the child's own prompt; `mode` is the parent's choice.
   *  `bakalariItem`: the school assignment it prepares (409 `already_prepared` when it is a task by now). */
  parentAssign: (code: string, prompt: string, mode: Mode, bakalariItem?: string) =>
    request<AssignOutcome>('/parent/assignments', {
      method: 'POST',
      body: bakalariItem ? { prompt, mode, bakalari_item: bakalariItem } : { prompt, mode },
      parentCode: code,
    }),
  parentRetryAssignment: (code: string, id: number) =>
    request<Assignment>(`/parent/assignments/${id}/retry`, { method: 'POST', body: {}, parentCode: code }),
  parentRemoveAssignment: (code: string, id: number) =>
    request<void>(`/parent/assignments/${id}`, { method: 'DELETE', parentCode: code }),
  /** The child's school system (Bakaláři or Edookit): new homework, tests and weak marks become tasks by
   *  themselves. */
  parentBakalari: (code: string) => request<BakalariStatus>('/parent/bakalari', { parentCode: code }),
  /** Sign in once (the password is used for that sign-in only and never stored); reading starts at once.
   *  400 `bakalari_login_failed` / `bakalari_extra_step` (the account wants a second factor) /
   *  `bakalari_bad_address`, 502 `bakalari_unreachable`. */
  parentBakalariConnect: (
    code: string,
    body: { system: SchoolSystem; school_url: string; username: string; password: string },
  ) =>
    request<BakalariStatus>('/parent/bakalari', { method: 'POST', body, parentCode: code }),
  parentBakalariSync: (code: string) =>
    request<BakalariStatus>('/parent/bakalari/sync', { method: 'POST', body: {}, parentCode: code }),
  parentBakalariDisconnect: (code: string) =>
    request<void>('/parent/bakalari', { method: 'DELETE', parentCode: code }),
  parentBakalariSchools: (code: string, town: string) =>
    request<BakalariSchool[]>(`/parent/bakalari/schools?town=${encodeURIComponent(town)}`, { parentCode: code }),

  /** Addresses that get emails about the child (every parent following them sees all). */
  parentMails: (code: string) => request<ParentMail[]>('/parent/mail', { parentCode: code }),
  /** Mails the address a confirmation link (again, for one not confirmed yet). 409 `mail_off` /
   *  `already_added` / `too_many`, 429 `wait`, 502 `mail_failed`. */
  parentAddMail: (
    code: string,
    body: { address: string; language: string; time_zone: string; weekly: boolean; evening: boolean },
  ) => request<ParentMail>('/parent/mail', { method: 'POST', body, parentCode: code }),
  parentChangeMail: (code: string, id: number, body: { weekly: boolean; evening: boolean }) =>
    request<ParentMail>(`/parent/mail/${id}`, { method: 'PUT', body, parentCode: code }),
  parentRemoveMail: (code: string, id: number) =>
    request<void>(`/parent/mail/${id}`, { method: 'DELETE', parentCode: code }),
  /** The link in an email (`/mail/confirm` or `/mail/stop`): 404 = the link doesn't work. */
  mailLink: (action: 'confirm' | 'stop', link: { id: number; token: string }) =>
    request<void>(`/mail/${action}`, { method: 'POST', body: link }),
  // ------------------------------------------------------------------------- admin
  adminLogin: (username: string, password: string) =>
    request<{ access_token: string; token_type: string; expires_in: number }>(
      '/admin/auth/login',
      { method: 'POST', body: { username, password } },
    ),
  adminDashboard: (token: string) => request<unknown>('/admin/dashboard', { bearer: token }),
  adminAudit: (token: string, params: Record<string, string> = {}) =>
    request<unknown>(`/admin/audit?${new URLSearchParams(params).toString()}`, { bearer: token }),
  /** The settings the backend runs with now + today's AI use per model (AdminConfigOut). */
  adminConfig: (token: string) => request<unknown>('/admin/config', { bearer: token }),
  /** Change an editable setting (models, daily budget); returns the updated ConfigItem. */
  adminSetConfig: (token: string, key: string, value: string | number | boolean) =>
    request<unknown>(`/admin/config/${encodeURIComponent(key)}`, { method: 'PUT', body: { value }, bearer: token }),
  /** Undo an admin change (back to the server's value, else the app default); returns the ConfigItem. */
  adminResetConfig: (token: string, key: string) =>
    request<unknown>(`/admin/config/${encodeURIComponent(key)}`, { method: 'DELETE', bearer: token }),
  adminContent: (token: string) => request<unknown>('/admin/content', { bearer: token }),
  /** Send a test email with the mail settings in effect (204; 409/502 with a reason code). */
  adminTestMail: (token: string, to: string) =>
    request<void>('/admin/mail/test', { method: 'POST', body: { to }, bearer: token }),
}

// --------------------------------------------------------------------------- SSE generation progress
export interface GenerationStreamHandlers {
  onStatus?: (d: { status: string }) => void
  onPlan?: (d: unknown) => void
  onSection?: (d: { ordinal: number; kind: string; title?: string }) => void
  onReady?: (d: { mode: string; lesson_id?: number | null; quiz_id?: number | null }) => void
  /** Terminal server-side failure (`failed` event). `message` is for logs only — never shown. */
  onFailed?: (d: { message?: string; code?: GenerationErrorCode | string | null }) => void
  /** The stream itself broke (dropped connection, proxy error, server restart). The stream is
   *  already closed when this fires; the caller falls back to polling `GET /requests/{id}`. */
  onConnectionLost?: () => void
}

export function streamGeneration(requestId: string, h: GenerationStreamHandlers): EventSource {
  const es = new EventSource(`${API_BASE}/requests/${requestId}/stream`)
  let closed = false
  const close = () => {
    closed = true
    es.close()
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const on = (name: string, cb?: (d: any) => void) => {
    if (!cb) return
    es.addEventListener(name, (ev: MessageEvent) => {
      if (closed) return
      let data: unknown
      try {
        data = JSON.parse(ev.data)
      } catch {
        return /* ignore malformed frame */
      }
      cb(data)
    })
  }
  on('status', h.onStatus)
  on('plan', h.onPlan)
  on('section', h.onSection)
  on('ready', (d) => {
    close()
    h.onReady?.(d ?? {})
  })
  // Backend terminal failure event is named 'failed' (not 'error') so it doesn't shadow the native
  // EventSource 'error' event that fires on transport drops.
  on('failed', (d) => {
    close()
    h.onFailed?.(d ?? {})
  })
  // Native transport error. EventSource would quietly keep reconnecting (forever on some phones), so
  // hand over to the caller's status polling instead — it is cheap and always reaches an end.
  es.onerror = () => {
    if (closed) return
    close()
    h.onConnectionLost?.()
  }
  return es
}
