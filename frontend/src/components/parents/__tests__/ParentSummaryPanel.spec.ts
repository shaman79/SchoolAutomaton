/**
 * The parent overview's time and drill-down: the total and its split, a column per day; choosing a
 * column lists only that day's lessons / tests, "Whole period" lists them all again. Overdue tasks
 * and badges earned are listed by name.
 */
import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'

import ParentSummaryPanel from '@/components/parents/ParentSummaryPanel.vue'
import { i18n } from '@/i18n'
import type { ActivityEntry, ParentSummary } from '@/types/session'

const t = i18n.global.t

function entry(day: string, title: string | null, seconds: number | null, over: Partial<ActivityEntry> = {}): ActivityEntry {
  return {
    day, kind: 'quiz', title, subject: 'math', seconds, answers: 0, correct: 0, result: null,
    progress: null, task: null, ...over,
  }
}

function summary(): ParentSummary {
  const days = ['2026-12-03', '2026-12-04', '2026-12-05', '2026-12-06', '2026-12-07', '2026-12-08', '2026-12-09']
  return {
    days: 7, since: days[0], active_days: 2, lessons: 1, quizzes_completed: 1, answers: 5, correct: 4,
    due_reviews: 0, topics: [], misconceptions: [],
    study_seconds: 2100, study_days: 2, bucket: 'day',
    time: days.map((start) => ({
      start,
      lesson_seconds: start === '2026-12-08' ? 1200 : 0,
      quiz_seconds: start === '2026-12-09' ? 600 : 0,
      review_seconds: start === '2026-12-09' ? 300 : 0,
    })),
    activity: [
      entry('2026-12-09', 'Násobilka 7', 600, { answers: 5, correct: 4, result: { correct: 4, total: 5 } }),
      entry('2026-12-09', null, 300, { kind: 'review', subject: null }),
      entry('2026-12-08', 'Koloběh vody', 1200, { kind: 'lesson', task: 'homework' }),
    ],
    tasks: {
      given: 2, done: 1, open: 1,
      overdue: [{
        id: 1, request_id: 'r1', mode: 'study', title: 'Koloběh vody', subject: 'science', created_at: null,
        status: 'ready', progress: null, result: null, origin: 'homework', due_on: '2026-12-07',
      }],
    },
    xp_gained: 120, topics_mastered: 2,
    progress: {
      level: 2, total_xp: 320, xp_to_next: 40, level_progress_pct: 50,
      streak: { current: 3, longest: 5, freeze_inventory: 2, is_perfect: true, frozen: false },
      daily_goal: 'regular', daily_progress_xp: 0, daily_goal_xp: 60,
      badges: [
        { code: 'first', title: 'First light', description: null, icon_url: null, unlocked_at: '2026-12-08T10:00:00Z', tier: 1, progress_numerator: 1, progress_denominator: 1 },
        { code: 'later', title: 'Polyglot', description: null, icon_url: null, unlocked_at: null, tier: 1, progress_numerator: 0, progress_denominator: 2 },
      ],
    },
  }
}

it('shows the time spent and lists one day once its column is chosen', async () => {
  const w = mount(ParentSummaryPanel, { props: { summary: summary() }, global: { plugins: [i18n] } })
  expect(w.text()).toContain('35 min')
  expect(w.text()).toContain(t('parents.time_kind.lesson', { time: '20 min' }))
  expect(w.text()).toContain(t('parents.time_average', { time: '18 min' }))

  const titles = () => w.findAll('.sa-psum__act .sa-psum__topic').map((n) => n.text())
  expect(titles()).toEqual(['Násobilka 7', t('parents.kind.review'), 'Koloběh vody', 'Koloběh vody'])

  const columns = w.findAll('[role="radio"]')
  expect(columns).toHaveLength(7)
  await columns[5].trigger('click') // 8 Dec
  expect(columns[5].attributes('aria-checked')).toBe('true')
  expect(titles()).toEqual(['Koloběh vody', 'Koloběh vody'])
  expect(w.text()).toContain(t('parents.task_from.homework'))

  await w.findAll('button').find((b) => b.text() === t('parents.activity_all'))!.trigger('click')
  expect(titles()).toHaveLength(4)
  expect(columns[5].attributes('aria-checked')).toBe('false')
})

it('names overdue tasks and the badges earned', () => {
  const w = mount(ParentSummaryPanel, { props: { summary: summary() }, global: { plugins: [i18n] } })
  expect(w.text()).toContain(t('parents.overdue_title', { n: 1 }))
  expect(w.text()).toContain('First light')
  expect(w.text()).toContain(t('parents.badge_new'))
  expect(w.text()).not.toContain('Polyglot')
  expect(w.text()).toContain(t('gamification.badges_progress', { unlocked: 1, total: 2 }))
})
