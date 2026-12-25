/** Hand-written types for what the stores/UI use. Full API surface: `src/types/api.ts` (generated). */

import type { ItemPublic, SubmittedValue } from './question'

export type DecisionType = 'proceed' | 'clarify' | 'refuse' | 'crisis'
export type Mode = 'study' | 'test'

export interface StructuredIntent {
  subject: string
  topic: string
  mode: Mode
  grade_band: string
  /** Exact school year (1 = first grade, 0 = kindergarten) when known; finer than grade_band. */
  school_year?: number | null
  age: number | null
  age_band: string
  language: string
  constraints: string[]
  is_educational: boolean
  off_task: boolean
  safety_flags: string[]
  injection_detected: boolean
  classifier_confidence: number
}

export interface CrisisResource {
  name: string
  phone?: string | null
  sms?: string | null
  url?: string | null
  country: string
  hours?: string | null
}

export type Decision =
  | { type: 'proceed'; request_id: string; mode: Mode; intent: StructuredIntent }
  | { type: 'clarify'; request_id: string; question: string; suggestions: string[] }
  | { type: 'refuse'; request_id: string; reason: string; redirect_suggestions: string[] }
  | {
      type: 'crisis'
      request_id: string
      message: string
      resources: CrisisResource[]
      disclosure: string
    }

export interface ProfileSettings {
  theme: string
  font: string
  font_scale: number
  reduced_motion: boolean
  sound: boolean
  locale: string
  /** BCP-47 education-system locale (en-US/en-GB/cs-CZ) driving generated content. */
  education_locale: string | null
  /** The learner's class as an exact school year; null = not set. */
  school_year: number | null
  daily_goal: 'casual' | 'regular' | 'serious' | 'intense'
  interleave_strength: number
  rest_days_per_week: number
  desired_retention: number
}

export interface ProfilePublic {
  id: number
  display_name: string | null
  total_xp: number
  level: number
  age_band: string
  primary_language: string
  created_at: string | null
}

export interface StreakInfo {
  current: number
  longest: number
  freeze_inventory: number
  is_perfect: boolean
  frozen: boolean
}

export interface BadgeInfo {
  code: string
  title: string
  description: string | null
  tier: number
  unlocked_at: string | null
  progress_numerator: number
  progress_denominator: number
  icon_url: string | null
}

export interface GamificationSnapshot {
  level: number
  total_xp: number
  xp_to_next: number
  level_progress_pct: number
  streak: StreakInfo
  daily_goal: string
  daily_progress_xp: number
  /** Today's target for daily_goal (server-defined; absent from an older server). */
  daily_goal_xp?: number
  badges: BadgeInfo[]
}

export interface ProfileEnvelope {
  profile: ProfilePublic
  settings: ProfileSettings
  gamification: GamificationSnapshot
}

export interface ProfileCreateOut {
  resume_code: string
  profile: ProfilePublic
  settings: ProfileSettings
}

/** Why generation failed (SSE `failed` event `code`, `GET /requests/{id}` `error_code`). */
export type GenerationErrorCode = 'busy' | 'unavailable' | 'budget' | 'failed'

export interface RequestStatus {
  request_id: string
  status: 'queued' | 'generating' | 'ready' | 'error'
  mode: Mode | null
  lesson_id: number | null
  quiz_id: number | null
  /** Set only when `status === 'error'`. */
  error_code?: GenerationErrorCode | null
}

export interface LearningSessionSummary {
  request_id: string
  mode: Mode
  status: 'queued' | 'generating' | 'ready' | 'error'
  lesson_id: number | null
  quiz_id: number | null
  title: string | null
  subject: string | null
  created_at: string | null
  /** Quiz only: the learner has a finished, graded attempt, so a review screen has content. */
  attempted?: boolean
  /** How far this learner got; null/absent = they haven't opened it yet. */
  progress?: SessionProgress | null
  /** History only: a task a parent gave. */
  assigned?: boolean
}

/** 1-based position in a session: lesson = parts revealed so far; quiz = the question they're on. */
export interface SessionProgress {
  position: number
  total: number
  completed: boolean
  last_active_at: string | null
}

export interface FeedbackBlock {
  text: string
  encouragement_focus: 'effort' | 'strategy' | 'progress'
}

export interface GradeResult {
  is_correct: boolean
  partial_credit: number
  correct_answer: unknown
  fsrs_rating: number
  next_due: string | null
  explanation: string | null
  misconception: { description: string; refutation: string } | null
  feedback: FeedbackBlock
  xp_awarded: number
  combo_multiplier: number
  mastery_delta: number
  new_badges: { code: string; title: string; tier: number }[]
  level_up: { from_level: number; to_level: number } | null
  /** Crisis net on free-text answers: when set, the answer was NOT graded or recorded (is_correct
   *  false, no XP, no correct answer). Show the support block instead of feedback and keep the
   *  question answerable. */
  support?: AnswerSupport | null
  /** The streak after this answer counted toward today (UTC day); absent when nothing was recorded
   *  (`support`) and on replayed answers. */
  streak?: StreakInfo | null
}

/** Same content as the crisis Decision: a supportive message, help resources, AI disclosure. */
export interface AnswerSupport {
  message: string
  resources: CrisisResource[]
  disclosure: string
}

// ----- resume where you left off -----
/** A previously graded answer replayed by the server: what was submitted + the result shown then. */
export interface RestoredAnswer {
  item_id: number
  submitted_value: SubmittedValue
  result: GradeResult
}
export interface LessonProgress {
  lesson_id: number
  /** Highest section ordinal the learner has revealed (the reader's reveal boundary). */
  revealed_up_to: number
  completed: boolean
  answers: RestoredAnswer[]
  /** Set when this call moved the boundary forward — a finished part counts toward the streak. */
  streak?: StreakInfo | null
  /** Badges that finished part unlocked (shown once, like an answer's). */
  new_badges?: { code: string; title: string; tier: number }[]
}
export interface AttemptStart {
  attempt_id: number
  started_at: string
  /** An open attempt already existed: `current_index` + `answers` say where to pick up. */
  resumed: boolean
  current_index: number
  answers: RestoredAnswer[]
}

// ----- lesson delivery -----
export interface AssetRef {
  /** null while a section visual is still generating (placeholder); set once ready. */
  hash: string | null
  url: string | null
  asset_type: string | null
  layout_slot: string
  alt_text: string
  caption: string | null
  svg_inline: string | null
  label_overlay: unknown[] | null
  /** 'pending' → render a placeholder; 'ready' → render the asset. Defaults 'ready' (sync paths). */
  status: 'pending' | 'ready'
}
export interface LessonObjective {
  text: string
  bloom_tier: number
  concept_id: number | null
}
export interface LessonSection {
  ordinal: number
  kind: string
  title: string | null
  body_markdown: string | null
  gated: boolean
  /** Progressive generation: pending = not generated yet, ready = filled. Absent ⇒ treat as ready. */
  gen_status?: 'pending' | 'ready' | 'error'
  assets: AssetRef[]
  items: ItemPublic[]
}
export interface Lesson {
  id: number
  request_id: string
  topic: string
  language: string
  grade_band: string
  school_year?: number | null
  subject: string
  objectives: LessonObjective[]
  measured_fkgl: number | null
  lexile_band: string | null
  estimated_duration_min: number | null
  sections: LessonSection[]
}

// ----- quiz delivery -----
export interface QuizQuestion {
  question_id: number
  ordinal: number
  points: number
  item: ItemPublic
}
export interface Quiz {
  id: number
  request_id: string
  title: string
  language: string
  grade_band: string
  school_year?: number | null
  subject: string
  quiz_type: string
  questions: QuizQuestion[]
}

// ----- quiz review (post-completion, answers revealed) -----
export interface QuizReviewItem {
  ordinal: number
  points: number
  item: ItemPublic
  submitted_value: unknown
  is_correct: boolean
  partial_credit: number
  correct_answer: unknown
  explanation: string | null
}
export interface QuizReview {
  quiz_id: number
  request_id: string
  title: string
  subject: string
  attempt_id: number
  completed_at: string | null
  correct_count: number
  total: number
  accuracy: number
  items: QuizReviewItem[]
}

/** One practised topic in the parent overview, judged in words (never a bare percentage). */
export interface TopicProgress {
  concept_id: number
  title: string
  subject: string
  answers: number
  correct: number
  status: 'confident' | 'mostly' | 'practice'
}

/** GET /profiles/me/summary — the calm parent overview of the last `days` days. */
export type StudyKind = 'lesson' | 'quiz' | 'review'

/** Time spent in one day (or month, in the year view); `start` is its first day (YYYY-MM-DD). */
export interface TimeBucket {
  start: string
  lesson_seconds: number
  quiz_seconds: number
  review_seconds: number
}

/** One lesson / test / review round on one day — the overview's drill-down. */
export interface ActivityEntry {
  day: string
  kind: StudyKind
  title: string | null
  subject: string | null
  /** null: worked on, but no time was counted (from before time was kept). */
  seconds: number | null
  answers: number
  correct: number
  /** A test finished that day: correct answers out of the questions. */
  result: { correct: number; total: number } | null
  progress: SessionProgress | null
  task: 'parent' | AssignmentOrigin | null
}

export interface TaskStats {
  given: number
  done: number
  open: number
  overdue: Assignment[]
}

/** GET /profiles/me/summary and /parent/summary. Whole UTC days from `since`; 365 = the last 12 months, per month. */
export interface ParentSummary {
  days: number
  since: string
  active_days: number
  lessons: number
  quizzes_completed: number
  answers: number
  correct: number
  due_reviews: number
  topics: TopicProgress[]
  misconceptions: string[]
  study_seconds: number
  /** Days with time counted (older learning has none). */
  study_days: number
  bucket: 'day' | 'month'
  time: TimeBucket[]
  activity: ActivityEntry[]
  tasks: TaskStats
  xp_gained: number
  topics_mastered: number
  progress: GamificationSnapshot
}

// --------------------------------------------------------------------------- parents
/** The learner's parent code (GET/POST /profiles/me/parent-code): follow from a parent's own device. */
export interface ParentCodeInfo {
  code: string
  created_at: string | null
  /** When a parent last opened the overview with it. */
  last_used_at: string | null
}

/** GET /parent/child — what a parent's device knows about the child it follows (no identity). */
export interface ParentChildInfo {
  school_year: number | null
  education_locale: string | null
}

/** An address that gets emails about a followed child (GET /parent/mail). Nothing but the confirmation
 *  goes there until its link is opened (`confirmed`). */
export interface ParentMail {
  id: number
  address: string
  confirmed: boolean
  weekly: boolean
  evening: boolean
}

/** preparing → ready → started → done; failed = couldn't be prepared (starting it retries). */
export type AssignmentStatus = 'preparing' | 'ready' | 'started' | 'done' | 'failed'

/** A task a parent gave (GET /profiles/me/assignments for the child, GET /parent/assignments). */
export interface Assignment {
  id: number
  request_id: string
  mode: Mode
  title: string
  subject: string | null
  created_at: string | null
  status: AssignmentStatus
  /** A study task's lesson once prepared: the learner can mark it finished. A test has none — it is
   *  done by doing it. */
  lesson_id?: number | null
  progress: SessionProgress | null
  /** A finished test: correct answers out of the questions. */
  result: { correct: number; total: number } | null
  /** Prepared from the school's system (new homework / an announced test / a weak mark); absent or null =
   *  the parent gave it. */
  origin?: AssignmentOrigin | null
  /** Homework: the day it is due; a test: the day it takes place (YYYY-MM-DD, the school's calendar day). */
  due_on?: string | null
}

export type AssignmentOrigin = 'homework' | 'exam' | 'mark'

/** The school systems a parent can connect. */
export type SchoolSystem = 'bakalari' | 'edookit'

/** ok — reading normally; login_needed — sign in again; unreachable — the school didn't answer lately. */
export type BakalariState = 'ok' | 'login_needed' | 'unreachable'

/** GET /parent/bakalari — the learner's school system (Bakaláři or Edookit), connected from a parent's device. */
export interface BakalariStatus {
  connected: boolean
  /** Which one is connected; null = none. */
  system: SchoolSystem | null
  /** The school's host there ("bakalari.zs-example.cz", "zs-example.edookit.net"). */
  school: string | null
  /** Its full address (to sign in again). */
  school_url: string | null
  state: BakalariState | null
  /** Homework and marks are being read right now. */
  syncing: boolean
  last_ok_at: string | null
  /** Tasks prepared from it in the last 30 days. */
  prepared: number
  /** Read but not a task (yet); null = not known, nothing was read since the server started. */
  waiting: BakalariWaiting[] | null
}

/** Why an item isn't a task: next — the next read prepares it; full — the child has many open tasks;
 *  budget — the day's AI budget is used up; vague — too little to go on; unsuitable — doesn't look like
 *  something to learn; other_class — not surely for this child's class, maybe a sibling's; done — ticked off
 *  at school. */
export type BakalariHold = 'next' | 'full' | 'budget' | 'vague' | 'unsuitable' | 'other_class' | 'done'

/** Homework or a test still ahead (or a recent weak mark) that isn't a task; the parent can prepare it by hand. */
export interface BakalariWaiting {
  /** Opaque; handed back to `parentAssign`. */
  key: string
  kind: AssignmentOrigin
  subject: string
  /** What the teacher wrote (plain text). */
  text: string
  mode: Mode
  /** Homework: the day it is due; a test: the day it takes place (YYYY-MM-DD). */
  due_on: string | null
  hold: BakalariHold
}

/** A school from Bakaláři's public directory (GET /parent/bakalari/schools). */
export interface BakalariSchool {
  name: string
  town: string
  url: string
}

/** POST /parent/assignments — the sanitizer's decision; `assignment` when it went ahead. */
export interface AssignOutcome {
  decision: Decision
  assignment: Assignment | null
}

/** GET /site — where the app lives (SA_PUBLIC_URL); null = wherever it is opened. */
export interface SiteInfo {
  public_url: string | null
}
