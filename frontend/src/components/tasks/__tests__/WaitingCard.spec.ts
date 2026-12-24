/**
 * Home: tasks from a parent, in one list at the top. Each row is one tap: a ready task opens the
 * lesson/quiz, a started one continues, one being prepared (or that failed) goes through the loading
 * screen. Started first; three rows, then fold. The learner's own unfinished session is not here
 * (ContinueRow). A lesson task can be marked finished (after a yes); a test can't.
 */
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, api: { finishLesson: vi.fn() } }
})

import WaitingCard from '@/components/tasks/WaitingCard.vue'
import { i18n } from '@/i18n'
import { ApiError, NETWORK_ERROR_STATUS, api } from '@/lib/api'
import type { Assignment } from '@/types/session'
import { clearToasts, makeRouter, stubDom, toastTexts } from '@/views/__tests__/fixtures'

const mocked = api as unknown as Record<string, Mock>

const t = i18n.global.t
const progress = (position: number, total: number) => ({ position, total, completed: false, last_active_at: null })

function task(id: number, over: Partial<Assignment> = {}): Assignment {
  return {
    id, request_id: `r${id}`, mode: 'test', title: `Task ${id}`, subject: 'math', created_at: null,
    status: 'ready', progress: null, result: null, ...over,
  }
}
function render(tasks: Assignment[]) {
  return mount(WaitingCard, { props: { tasks }, global: { plugins: [i18n, makeRouter()] } })
}

it('one tap each, the right way for where it is; started ones first', () => {
  const w = render([
    task(1, { status: 'preparing' }),
    task(2, { mode: 'study', status: 'started', progress: progress(3, 8) }),
    task(3),
    task(4),
  ])
  expect(w.find('h2').text()).toBe(t('tasks.waiting_title'))
  const links = w.findAll('a')
  expect(links.map((a) => a.attributes('href'))).toEqual(['/lesson/r2', '/loading/r1', '/test/r3'])
  expect(links[0].text()).toContain(t('common.continue'))
  expect(links[0].text()).toContain(t('progress.part', { current: 3, total: 8 }))
  expect(links[1].text()).toContain(t('tasks.preparing'))
  expect(links[2].text()).toContain(t('tasks.start'))
  // The fourth is folded away.
  expect(w.text()).toContain(t('tasks.more', { n: 1 }))
})

it('says when homework is due and when a test at school is', () => {
  vi.useFakeTimers({ now: new Date(2026, 10, 25, 21, 0), toFake: ['Date'] }) // Wednesday
  try {
    const w = render([
      task(1, { origin: 'homework', due_on: '2026-11-27' }),
      task(2, { origin: 'exam', due_on: '2026-11-27' }),
      task(3, { origin: 'exam', due_on: '2026-11-24' }),
    ])
    const [homework, exam, over] = w.findAll('a').map((a) => a.text())
    expect(homework).toContain('Homework due Friday')
    expect(exam).toContain('Test on Friday')
    expect(over).not.toContain('Test on')
  } finally {
    vi.useRealTimers()
  }
})

it('shows a tidy title', () => {
  const w = render([task(1, { title: 'zlomky na obrázcích (vysvětlení zlomků pomocí obrázků)' })])
  expect(w.find('a').text()).toContain('Zlomky na obrázcích')
  expect(w.find('a').text()).not.toContain('vysvětlení')
})

it('a task that could not be prepared is retried from the loading screen', () => {
  const w = render([task(1, { status: 'failed' })])
  expect(w.find('a').attributes('href')).toBe('/loading/r1')
  expect(w.text()).toContain(t('tasks.failed_hint'))
})

it('shows three and folds the rest away', async () => {
  const w = render([1, 2, 3, 4, 5].map((n) => task(n)))
  expect(w.findAll('li')).toHaveLength(3)
  await w.findAll('button').find((b) => b.text() === t('tasks.more', { n: 2 }))!.trigger('click')
  expect(w.findAll('li')).toHaveLength(5)
})

it('renders nothing when nothing waits', () => {
  expect(render([]).find('section').exists()).toBe(false)
})

describe('marking a lesson task finished', () => {
  beforeEach(() => {
    stubDom()
    vi.clearAllMocks()
    clearToasts()
  })
  const tasks = () => [
    task(1, { mode: 'study', lesson_id: 7, status: 'started', progress: progress(2, 5) }),
    task(2), // a test: done by doing it
    task(3, { mode: 'study', status: 'preparing' }), // no lesson yet
  ]
  const finishButtons = (w: ReturnType<typeof render>) => w.findAll('button[data-finish]')

  it('only a lesson offers it, and it asks first', async () => {
    mocked.finishLesson.mockResolvedValue(undefined)
    const w = render(tasks())
    const ticks = finishButtons(w)
    expect(ticks).toHaveLength(1)
    expect(ticks[0].attributes('aria-label')).toBe(t('tasks.finish', { title: 'Task 1' }))
    await ticks[0].trigger('click')
    expect(mocked.finishLesson).not.toHaveBeenCalled()
    const ask = w.find('[role="group"]')
    expect(ask.text()).toContain(t('tasks.finish_confirm', { title: 'Task 1' }))

    await ask.findAll('button')[0].trigger('click')
    await flushPromises()
    expect(mocked.finishLesson).toHaveBeenCalledWith(7)
    expect(w.emitted('finished')).toEqual([[1]])
    expect(toastTexts()).toEqual([t('tasks.finished_toast', { title: 'Task 1' })])
  })

  it('"Not yet" changes nothing', async () => {
    const w = render(tasks())
    await finishButtons(w)[0].trigger('click')
    const notYet = w.find('[role="group"]').findAll('button')[1]
    expect(notYet.text()).toBe(t('tasks.finish_no'))
    await notYet.trigger('click')
    expect(w.find('[role="group"]').exists()).toBe(false)
    expect(mocked.finishLesson).not.toHaveBeenCalled()
    expect(w.emitted('finished')).toBeUndefined()
  })

  it('a failure says so and keeps the task', async () => {
    mocked.finishLesson.mockRejectedValue(new ApiError(NETWORK_ERROR_STATUS, 'net'))
    const w = render(tasks())
    await finishButtons(w)[0].trigger('click')
    await w.find('[role="group"]').findAll('button')[0].trigger('click')
    await flushPromises()
    expect(w.emitted('finished')).toBeUndefined()
    expect(toastTexts()).toHaveLength(1)
    expect(w.find('[role="group"]').exists()).toBe(true)
  })
})
