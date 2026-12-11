<script setup lang="ts">
/**
 * The calm parent overview of the period (a ParentSummary), in reading order: time spent learning
 * (the total, its split, and a column per day — per month in the year view) with the period's numbers
 * under it, what was worked on day by day (choosing a column shows only that day
 * or month), tasks (and which are past their due day), level, streak and badges, practised topics
 * judged in words ("confident / mostly / worth practising" — never bare percentages or rankings), the
 * mix-ups met, reviews waiting (only when some are), and how to help (folded away — the same four
 * tips every visit). Groups carry an icon + heading, so meaning never rests on colour alone.
 * Mobile-first.
 *
 * `remote` (a parent's own phone): no "start the review" button — it would start it there. With
 * `canAssign` a topic worth practising offers "Practise", which becomes a quiz task.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import SaButton from '@/components/common/SaButton.vue'
import SaIcon, { type IconName } from '@/components/common/SaIcon.vue'
import { calendarDay, displayTitle, durationLabel, progressLabel, subjectLabel, topicLabel } from '@/lib/format'
import type { ActivityEntry, Assignment, ParentSummary, StudyKind, TopicProgress } from '@/types/session'

import StudyTimeChart from './StudyTimeChart.vue'

const props = withDefaults(
  defineProps<{ summary: ParentSummary; remote?: boolean; canAssign?: boolean }>(),
  { remote: false, canAssign: false },
)
const emit = defineEmits<{ (e: 'assign', topic: TopicProgress): void }>()

const { t, tm, d } = useI18n()

const GROUPS: { status: TopicProgress['status']; icon: IconName }[] = [
  { status: 'confident', icon: 'star' },
  { status: 'mostly', icon: 'check' },
  { status: 'practice', icon: 'hint' },
]

const groups = computed(() =>
  GROUPS.map((g) => ({
    ...g,
    // Names as a parent reads them (an older identifier-like name shows as words).
    topics: props.summary.topics
      .filter((topic) => topic.status === g.status)
      .map((topic) => ({ ...topic, title: topicLabel(topic.title) })),
  })).filter((g) => g.topics.length > 0),
)

const tips = computed<string[]>(() => {
  const raw = tm('parents.tips') as unknown
  return Array.isArray(raw) ? (raw as string[]) : []
})

const isEmpty = computed(
  () =>
    props.summary.answers === 0 &&
    props.summary.lessons === 0 &&
    props.summary.study_seconds === 0 &&
    props.summary.activity.length === 0,
)

// ------------------------------------------------------------------ time spent
const KINDS: StudyKind[] = ['lesson', 'quiz', 'review']
const timeSplit = computed(() => {
  const totals = { lesson: 0, quiz: 0, review: 0 }
  for (const b of props.summary.time) {
    totals.lesson += b.lesson_seconds
    totals.quiz += b.quiz_seconds
    totals.review += b.review_seconds
  }
  const parts = KINDS.filter((k) => totals[k] > 0).map((k) =>
    t(`parents.time_kind.${k}`, { time: durationLabel(totals[k]) }),
  )
  if (props.summary.study_days > 0) {
    parts.push(t('parents.time_average', { time: durationLabel(props.summary.study_seconds / props.summary.study_days) }))
  }
  return parts.join(' · ')
})

// ------------------------------------------------------------------ what was worked on, day by day
/** The chosen column (its first day), or null for the whole period. */
const selected = ref<string | null>(null)
const DAYS_SHOWN = 5
const dayLimit = ref(DAYS_SHOWN)
// A new period (or a refresh that no longer has that column) shows the whole period again.
watch(
  () => props.summary,
  (s) => {
    if (selected.value && !s.time.some((b) => b.start === selected.value)) selected.value = null
  },
)
watch(selected, () => (dayLimit.value = DAYS_SHOWN))

const inSelection = (e: ActivityEntry) =>
  !selected.value ||
  (props.summary.bucket === 'month' ? e.day.slice(0, 7) === selected.value.slice(0, 7) : e.day === selected.value)
const dayGroups = computed(() => {
  const groups: { day: string; label: string; seconds: number; entries: ActivityEntry[] }[] = []
  for (const e of props.summary.activity.filter(inSelection)) {
    let g = groups[groups.length - 1]
    if (!g || g.day !== e.day) {
      g = { day: e.day, label: d(calendarDay(e.day), 'weekday_day'), seconds: 0, entries: [] }
      groups.push(g)
    }
    g.entries.push(e)
    g.seconds += e.seconds ?? 0
  }
  return groups
})
const shownDays = computed(() => (selected.value ? dayGroups.value : dayGroups.value.slice(0, dayLimit.value)))
const activityTitle = computed(() => {
  if (!selected.value) return t('parents.activity_title')
  const first = calendarDay(selected.value)
  return props.summary.bucket === 'month' ? d(first, 'month') : d(first, 'weekday_day')
})
const someUntimed = computed(() => shownDays.value.some((g) => g.entries.some((e) => e.seconds === null)))

const KIND_ICON: Record<StudyKind, IconName> = { lesson: 'books', quiz: 'trophy', review: 'refresh' }
function entryMeta(e: ActivityEntry): string {
  // A review round's title already says what it is.
  const parts = e.kind === 'review' ? [] : [t(`parents.kind.${e.kind}`)]
  if (e.subject) parts.push(subjectLabel(e.subject))
  if (e.task) parts.push(t(`parents.task_from.${e.task}`))
  if (e.result) parts.push(t('parent.status.result', { correct: e.result.correct, total: e.result.total }))
  else if (e.answers > 0) parts.push(t('parents.answers_value', { n: e.answers, correct: e.correct }))
  else if (e.kind !== 'review') {
    const where = progressLabel({ mode: e.kind === 'quiz' ? 'test' : 'study', progress: e.progress })
    if (where) parts.push(where)
  }
  return parts.join(' · ')
}

// ------------------------------------------------------------------ tasks
const tasks = computed(() => props.summary.tasks)
function taskState(a: Assignment): string {
  if (a.status !== 'started') return t(`parent.status.${a.status}`)
  return t('parent.status.started', { progress: progressLabel(a) ?? '' })
}

// ------------------------------------------------------------------ level, streak, badges
const progress = computed(() => props.summary.progress)
const badgesEarned = computed(() =>
  progress.value.badges
    .filter((b) => b.unlocked_at)
    .sort((x, y) => (y.unlocked_at ?? '').localeCompare(x.unlocked_at ?? '')),
)
const since = computed(() => calendarDay(props.summary.since))
const isNew = (unlockedAt: string | null) => !!unlockedAt && new Date(unlockedAt) >= since.value
</script>

<template>
  <div class="sa-psum">
    <p v-if="isEmpty" class="sa-card sa-psum__note">{{ t('parents.empty', { n: summary.days }) }}</p>

    <template v-else>
      <!-- Time spent learning (the total, its split, a column per day / month), then the period's numbers -->
      <section class="sa-card sa-psum__section" aria-labelledby="sa-psum-time">
        <h3 id="sa-psum-time" class="sa-psum__h3">
          <SaIcon name="clock" :size="18" />
          {{ t('parents.time_title') }}
        </h3>
        <template v-if="summary.study_seconds > 0">
          <p class="sa-psum__hero">{{ durationLabel(summary.study_seconds) }}</p>
          <p class="sa-psum__meta">{{ timeSplit }}</p>
          <StudyTimeChart
            class="mt-2"
            :buckets="summary.time"
            :bucket="summary.bucket"
            :selected="selected"
            @select="selected = $event"
          />
        </template>
        <p v-else class="sa-psum__meta">{{ t('parents.time_none') }}</p>
        <dl class="sa-psum__stats">
          <div class="sa-psum__stat">
            <dt>{{ t('parents.active_days') }}</dt>
            <dd>{{ t('parents.of_days', { n: summary.active_days, total: summary.days }) }}</dd>
          </div>
          <div class="sa-psum__stat">
            <dt>{{ t('parents.lessons') }}</dt>
            <dd>{{ summary.lessons }}</dd>
          </div>
          <div class="sa-psum__stat">
            <dt>{{ t('parents.quizzes') }}</dt>
            <dd>{{ summary.quizzes_completed }}</dd>
          </div>
          <div class="sa-psum__stat">
            <dt>{{ t('parents.answers') }}</dt>
            <dd>{{ t('parents.answers_of', { n: summary.answers, correct: summary.correct }) }}</dd>
          </div>
        </dl>
      </section>

      <!-- What was worked on, day by day (only the chosen day / month once a column is chosen) -->
      <section v-if="summary.activity.length" class="sa-card sa-psum__section" aria-labelledby="sa-psum-activity">
        <div class="sa-psum__bar">
          <h3 id="sa-psum-activity" class="sa-psum__h3" aria-live="polite">{{ activityTitle }}</h3>
          <SaButton v-if="selected" variant="ghost" size="sm" @click="selected = null">
            {{ t('parents.activity_all') }}
          </SaButton>
        </div>
        <p v-if="!shownDays.length" class="sa-psum__meta">{{ t('parents.activity_none') }}</p>
        <div v-for="g in shownDays" :key="g.day" class="sa-psum__day">
          <h4 v-if="summary.bucket === 'month' || !selected" class="sa-psum__h4 sa-psum__day-head">
            <span>{{ g.label }}</span>
            <span v-if="g.seconds && g.entries.length > 1" class="sa-psum__day-time">{{ durationLabel(g.seconds) }}</span>
          </h4>
          <ul class="sa-psum__list">
            <li v-for="(e, i) in g.entries" :key="i" class="sa-psum__act">
              <SaIcon :name="KIND_ICON[e.kind]" :size="18" class="sa-psum__act-icon" />
              <span class="sa-psum__topic-text">
                <span class="sa-psum__topic">{{ e.title ? displayTitle(e.title) : t('parents.kind.review') }}</span>
                <span v-if="entryMeta(e)" class="sa-psum__meta">{{ entryMeta(e) }}</span>
              </span>
              <span v-if="e.seconds !== null" class="sa-psum__act-time">{{ durationLabel(e.seconds) }}</span>
            </li>
          </ul>
        </div>
        <p v-if="someUntimed" class="sa-psum__meta">{{ t('parents.activity_untimed') }}</p>
        <SaButton
          v-if="!selected && dayGroups.length > dayLimit"
          variant="subtle"
          size="sm"
          class="sa-psum__more"
          @click="dayLimit += DAYS_SHOWN"
        >
          {{ t('parents.activity_more') }}
        </SaButton>
      </section>

      <!-- Topics judged in words -->
      <section v-if="groups.length" class="sa-card sa-psum__section">
        <h3 class="sa-psum__h3">{{ t('parents.topics_title') }}</h3>
        <div v-for="g in groups" :key="g.status" class="sa-psum__group" :data-status="g.status">
          <h4 class="sa-psum__h4">
            <SaIcon :name="g.icon" :size="18" />
            {{ t(`parents.status.${g.status}`) }}
          </h4>
          <ul class="sa-psum__list">
            <li v-for="topic in g.topics" :key="topic.concept_id" class="sa-psum__topic-row">
              <span class="sa-psum__topic-text">
                <span class="sa-psum__topic">{{ topic.title }}</span>
                <span class="sa-psum__meta">
                  {{ subjectLabel(topic.subject) }} ·
                  {{ t('parents.topic_answers', { correct: topic.correct, n: topic.answers }) }}
                </span>
              </span>
              <SaButton
                v-if="canAssign && topic.status === 'practice'"
                variant="subtle"
                size="sm"
                icon="sparkle"
                class="sa-psum__assign"
                :aria-label="`${t('parent.practise')}: ${topic.title}`"
                @click="emit('assign', topic)"
              >
                {{ t('parent.practise') }}
              </SaButton>
            </li>
          </ul>
        </div>
      </section>

      <!-- Wrong ideas met in the period -->
      <section v-if="summary.misconceptions.length" class="sa-card sa-psum__section">
        <h3 class="sa-psum__h3">{{ t('parents.misconceptions_title') }}</h3>
        <p class="sa-psum__meta">{{ t('parents.misconceptions_hint') }}</p>
        <ul class="sa-psum__list sa-psum__list--plain">
          <li v-for="m in summary.misconceptions" :key="m">{{ m }}</li>
        </ul>
      </section>
    </template>

    <!-- Tasks: given in the period, done, open now — and any past their due day -->
    <section v-if="tasks.given || tasks.open" class="sa-card sa-psum__section" aria-labelledby="sa-psum-tasks">
      <h3 id="sa-psum-tasks" class="sa-psum__h3">{{ t('parents.tasks_title') }}</h3>
      <dl class="sa-psum__mini">
        <div class="sa-psum__stat">
          <dt>{{ t('parents.tasks_given') }}</dt>
          <dd>{{ tasks.given }}</dd>
        </div>
        <div class="sa-psum__stat">
          <dt>{{ t('parents.tasks_done') }}</dt>
          <dd>{{ tasks.done }}</dd>
        </div>
        <div class="sa-psum__stat">
          <dt>{{ t('parents.tasks_open') }}</dt>
          <dd>{{ tasks.open }}</dd>
        </div>
      </dl>
      <div v-if="tasks.overdue.length" class="sa-psum__group" data-status="overdue">
        <h4 class="sa-psum__h4">
          <SaIcon name="clock" :size="18" />
          {{ t('parents.overdue_title', { n: tasks.overdue.length }) }}
        </h4>
        <ul class="sa-psum__list">
          <li v-for="a in tasks.overdue" :key="a.id" class="sa-psum__act">
            <span class="sa-psum__topic-text">
              <span class="sa-psum__topic">{{ displayTitle(a.title) }}</span>
              <span class="sa-psum__meta">
                {{ t('parents.overdue_due', { day: d(calendarDay(a.due_on ?? ''), 'day') }) }} · {{ taskState(a) }}
              </span>
            </span>
          </li>
        </ul>
      </div>
    </section>

    <!-- Level, streak and badges (as they are now; XP and new badges in the period) -->
    <section class="sa-card sa-psum__section" aria-labelledby="sa-psum-progress">
      <h3 id="sa-psum-progress" class="sa-psum__h3">{{ t('parents.progress_title') }}</h3>
      <dl class="sa-psum__mini sa-psum__mini--4">
        <div class="sa-psum__stat">
          <dt>{{ t('parents.level_xp', { xp: progress.total_xp }) }}</dt>
          <dd>{{ t('parents.level', { level: progress.level }) }}</dd>
        </div>
        <div class="sa-psum__stat">
          <dt>{{ t('parents.xp_gained') }}</dt>
          <dd>+{{ summary.xp_gained }} XP</dd>
        </div>
        <div class="sa-psum__stat">
          <dt>{{ t('gamification.streak_longest', { n: progress.streak.longest }) }}</dt>
          <dd>{{ t('gamification.streak_count', { count: progress.streak.current }, progress.streak.current) }}</dd>
        </div>
        <div class="sa-psum__stat">
          <dt>{{ t('parents.mastered') }}</dt>
          <dd>{{ summary.topics_mastered }}</dd>
        </div>
      </dl>
      <h4 class="sa-psum__h4">
        <SaIcon name="trophy" :size="18" />
        {{ t('gamification.badges_progress', { unlocked: badgesEarned.length, total: progress.badges.length }) }}
      </h4>
      <ul v-if="badgesEarned.length" class="sa-psum__badges">
        <li v-for="b in badgesEarned" :key="b.code" class="sa-psum__badge">
          {{ b.title }}
          <span v-if="isNew(b.unlocked_at)" class="sa-psum__new">{{ t('parents.badge_new') }}</span>
        </li>
      </ul>
      <p v-else class="sa-psum__meta">{{ t('parents.badges_none') }}</p>
    </section>

    <!-- Reviews: only when some are waiting (otherwise there is nothing to do or say) -->
    <section v-if="summary.due_reviews > 0" class="sa-card sa-psum__section sa-psum__reviews">
      <h3 class="sa-psum__h3">{{ t('parents.reviews_title') }}</h3>
      <p>
        {{ t('daily.cta_count', { n: summary.due_reviews }, summary.due_reviews) }}.
        {{ t('parents.reviews_hint') }}
      </p>
      <SaButton v-if="!remote" variant="primary" block :to="{ name: 'daily' }">{{ t('daily.cta') }}</SaButton>
    </section>

    <!-- How to help: the same tips every time, so folded away -->
    <details class="sa-card sa-psum__tips">
      <summary class="sa-psum__summary">
        <SaIcon name="hint" :size="18" />
        <span>{{ t('parents.tips_title') }}</span>
      </summary>
      <ul class="sa-psum__list sa-psum__list--plain">
        <li v-for="(tip, i) in tips" :key="i">{{ tip }}</li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.sa-psum {
  container: sa-psum / inline-size;
  display: flex;
  flex-direction: column;
  gap: 0.85rem;
}
.sa-psum__note {
  margin: 0;
  padding: 1.25rem 1.1rem;
  text-align: center;
  line-height: 1.5;
  color: var(--color-ink-soft);
}
/* The period's numbers under the time: 2 × 2 on a phone, a single row once there is room. */
.sa-psum__stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem 0.75rem;
  margin: 0.5rem 0 0;
  padding-top: 0.9rem;
  border-top: 1px solid var(--color-line);
}
@container sa-psum (min-width: 34rem) {
  .sa-psum__stats {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
.sa-psum__stat {
  display: flex;
  flex-direction: column-reverse; /* the number reads first, its label below */
  justify-content: flex-end;
  gap: 0.1rem;
  min-width: 0;
}
.sa-psum__stat dt {
  font-size: 0.8rem;
  line-height: 1.3;
  color: var(--color-ink-soft);
}
.sa-psum__stat dd {
  margin: 0;
  font-size: 1.35rem;
  font-weight: 700;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.sa-psum__section {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  padding: 1.1rem;
}
.sa-psum__section p {
  margin: 0;
  line-height: 1.5;
}
.sa-psum__h3 {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin: 0;
  font-size: 1.05rem;
  font-weight: 700;
}
.sa-psum__h3 :deep(svg) {
  color: var(--color-ink-soft);
}
/* Group and day labels: small and quiet, so the topics and lessons under them carry the weight. */
.sa-psum__h4 {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  margin: 0.35rem 0 0.3rem;
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--color-ink-soft);
}
/* A quiet accent rail per group; the icon + heading carry the meaning (never colour alone). */
.sa-psum__group {
  border-left: 4px solid var(--color-line);
  padding-left: 0.75rem;
}
.sa-psum__group[data-status='confident'] {
  border-left-color: var(--color-mint);
}
.sa-psum__group[data-status='practice'] {
  border-left-color: var(--color-sun);
}
.sa-psum__list {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.sa-psum__list--plain {
  padding-left: 1.2rem;
  list-style: disc;
  line-height: 1.5;
}
.sa-psum__list--plain li {
  display: list-item;
}
/* Topic text, then (on a parent's phone) "Practise" beside it, or below on a narrow screen. */
.sa-psum__topic-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
}
.sa-psum__topic-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1 1 11rem;
}
.sa-psum__topic {
  font-weight: 600;
  line-height: 1.35;
  overflow-wrap: break-word;
}
.sa-psum__assign {
  flex: 0 0 auto;
  margin-left: -0.85rem; /* under the topic on a phone, its text lines up with the topic's */
}
.sa-psum__meta {
  font-size: 0.85rem;
  line-height: 1.45;
  color: var(--color-ink-soft);
}
.sa-psum__hero {
  font-size: 2.25rem;
  font-weight: 800;
  line-height: 1.1;
  letter-spacing: -0.01em;
}
.sa-psum__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem 0.75rem;
}
/* Numbers inside a card: a row of three (four: 2 × 2 on a narrow phone). */
.sa-psum__mini {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.75rem;
  margin: 0;
}
.sa-psum__mini--4 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
@container sa-psum (min-width: 34rem) {
  .sa-psum__mini--4 {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
.sa-psum__day + .sa-psum__day {
  padding-top: 0.75rem;
  border-top: 1px solid var(--color-line);
}
.sa-psum__day-head {
  justify-content: space-between;
  margin-top: 0;
}
.sa-psum__day-time {
  text-transform: none;
  letter-spacing: normal;
  font-variant-numeric: tabular-nums;
}
.sa-psum__act {
  display: flex;
  align-items: flex-start;
  gap: 0.6rem;
}
.sa-psum__act-icon {
  margin-top: 0.2rem;
  color: var(--color-ink-soft);
}
.sa-psum__act-time {
  flex: 0 0 auto;
  margin-left: auto;
  font-size: 0.9rem;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  color: var(--color-ink-soft);
}
.sa-psum__more {
  align-self: flex-start;
  margin-left: -0.85rem; /* the text lines up with the list; the padding stays as the tap area */
}
.sa-psum__group[data-status='overdue'] {
  border-left-color: var(--color-coral);
}
.sa-psum__badges {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.sa-psum__badge {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.3rem 0.75rem;
  border-radius: var(--radius-pill);
  background: var(--color-surface-2);
  font-size: 0.9rem;
  font-weight: 600;
}
/* Earned in the period: a word, not only a colour. */
.sa-psum__new {
  padding: 0 0.4rem;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--color-sun) 35%, var(--color-surface));
  font-size: 0.75rem;
  font-weight: 700;
}
.sa-psum__reviews {
  border-color: color-mix(in srgb, var(--color-sky) 40%, var(--color-line));
  background: color-mix(in srgb, var(--color-sky) 8%, var(--color-surface));
}
.sa-psum__tips {
  padding: 0 1.1rem;
}
.sa-psum__tips[open] {
  padding-bottom: 1rem;
}
.sa-psum__summary {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  min-height: var(--tap-min);
  padding: 0.35rem 0;
  font-weight: 700;
  cursor: pointer;
  list-style: none;
}
.sa-psum__summary::-webkit-details-marker {
  display: none;
}
.sa-psum__summary::after {
  content: '';
  margin-left: auto;
  width: 0.55rem;
  height: 0.55rem;
  border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor;
  transform: rotate(45deg);
  transition: transform 0.15s;
}
.sa-psum__tips[open] .sa-psum__summary::after {
  transform: rotate(-135deg);
}
.sa-psum__summary:focus-visible {
  outline: 3px solid var(--color-primary);
  outline-offset: 2px;
  border-radius: 4px;
}
</style>
