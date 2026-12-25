/**
 * "For parents" (/parent), the one place for parents: add a child from the shared link (the code
 * leaves the address bar), refuse the child's own learning code, give a task and follow it until
 * it's ready, turn a weak topic into a quiz task, switch the period, fold finished tasks away, keep
 * rarer actions behind "⋯", show a followed child's code again for another device, say plainly when a
 * code stopped working — and on the child's own device, show its overview with the parent code (and,
 * at the top, the way to enter one for a child followed from here).
 */
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { afterEach, beforeEach, expect, it, vi, type Mock } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    api: {
      parentChild: vi.fn(),
      parentSummary: vi.fn(),
      parentAssignments: vi.fn(),
      parentAssign: vi.fn(),
      parentRetryAssignment: vi.fn(),
      parentRemoveAssignment: vi.fn(),
      getSummary: vi.fn(),
      getParentCode: vi.fn(),
      // The child's school Bakaláři card (its own spec covers it): not connected.
      parentBakalari: vi.fn(async () => ({
        connected: false, system: null, school: null, school_url: null, state: null, syncing: false,
        last_ok_at: null, prepared: 0, waiting: null,
      })),
    },
  }
})

// The QR / share sheet / clipboard, as a browser would do them.
vi.mock('@/lib/share', () => ({
  qrDataUrl: vi.fn(async (url: string) => `data:image/png;base64,${btoa(url)}`),
  shareOrCopy: vi.fn(async () => 'copied'),
  writeClipboard: vi.fn(async () => true),
}))

import { i18n } from '@/i18n'
import { ApiError, api, setResumeCode } from '@/lib/api'
import { shareOrCopy, writeClipboard } from '@/lib/share'
import { MAX_OPEN_TASKS } from '@/lib/limits'
import { useParentStore } from '@/stores/parent'
import type { Assignment, BakalariStatus, ParentSummary } from '@/types/session'
import ParentView from '@/views/ParentView.vue'

import { clearToasts, makeRouter, stubDom } from './fixtures'

const mocked = api as unknown as Record<string, Mock>
const t = i18n.global.t
let pinia: Pinia
const mounted: { unmount: () => void }[] = []

function summary(days = 7): ParentSummary {
  return {
    days, active_days: 2, lessons: 1, quizzes_completed: 1, answers: 5, correct: 3, due_reviews: 2,
    topics: [
      { concept_id: 1, title: 'Zlomky', subject: 'math', answers: 3, correct: 1, status: 'practice' },
      { concept_id: 2, title: 'Sčítání', subject: 'math', answers: 4, correct: 4, status: 'confident' },
    ],
    misconceptions: [],
    since: '2026-12-03', study_seconds: 0, study_days: 0, bucket: 'day', time: [], activity: [],
    tasks: { given: 0, done: 0, open: 0, overdue: [] }, xp_gained: 0, topics_mastered: 0,
    progress: {
      level: 1, total_xp: 0, xp_to_next: 100, level_progress_pct: 0,
      streak: { current: 0, longest: 0, freeze_inventory: 2, is_perfect: true, frozen: false },
      daily_goal: 'regular', daily_progress_xp: 0, daily_goal_xp: 60, badges: [],
    },
  }
}
function task(over: Partial<Assignment> = {}): Assignment {
  return {
    id: 1, request_id: 'r1', mode: 'test', title: 'Násobilka 7', subject: 'math',
    created_at: new Date().toISOString(), status: 'preparing', progress: null, result: null, ...over,
  }
}

async function mountAt(path = '/parent') {
  const router = makeRouter()
  await router.push(path)
  await router.isReady()
  // Attached, so focus moves can be checked.
  const w = mount(ParentView, { global: { plugins: [pinia, i18n, router] }, attachTo: document.body })
  mounted.push(w)
  await flushPromises()
  return { w, router }
}

function follow(name = 'Anička') {
  const store = useParentStore()
  store.children = [{ id: 'c1', code: 'ABCDE-FGHJK', name, addedAt: '2026-11-01T00:00:00Z' }]
  store.selectedId = 'c1'
  return store
}

/** Submit the form a field belongs to (as Enter / the submit button would). */
async function submitFormOf(w: ReturnType<typeof mount>, selector: string) {
  const el = w.find(selector).element as HTMLInputElement | HTMLTextAreaElement
  el.form!.dispatchEvent(new Event('submit'))
  await flushPromises()
}

function button(w: ReturnType<typeof mount>, text: string) {
  const b = w.findAll('button').find((x) => x.text().trim() === text)
  if (!b) throw new Error(`no button "${text}"`)
  return b
}
/** Open a "⋯" menu (by its accessible name) and pick an item. */
async function pick(w: ReturnType<typeof mount>, menuLabel: string, item: string) {
  await w.find(`button[aria-label="${menuLabel}"]`).trigger('click')
  await flushPromises()
  await button(w, item).trigger('click')
  await flushPromises()
}

beforeEach(() => {
  stubDom()
  Element.prototype.scrollIntoView = vi.fn()
  vi.useFakeTimers()
  pinia = createPinia()
  setActivePinia(pinia)
  vi.clearAllMocks()
  clearToasts()
  setResumeCode(null)
  mocked.parentChild.mockResolvedValue({ school_year: 3, education_locale: 'en-US' })
  mocked.parentSummary.mockImplementation(async (_code: string, days: number) => summary(days))
  mocked.parentAssignments.mockResolvedValue([])
  mocked.getSummary.mockImplementation(async (days: number) => summary(days))
  mocked.getParentCode.mockResolvedValue(null)
})
afterEach(() => {
  while (mounted.length) mounted.pop()!.unmount()
  setResumeCode(null)
  vi.useRealTimers()
})

it('adds a child from the shared link, takes the code out of the address bar, and asks for a name', async () => {
  const { w, router } = await mountAt('/parent?code=abcde-fghjk')
  expect(router.currentRoute.value.query).toEqual({})
  expect(mocked.parentChild).toHaveBeenCalledWith('ABCDE-FGHJK')
  const name = w.find('#sa-child-name')
  expect(document.activeElement).toBe(name.element)
  await name.setValue('Anička')
  await submitFormOf(w, '#sa-child-name')
  expect(w.find('h1').text()).toBe('Anička')
  expect(useParentStore().children[0]).toMatchObject({ code: 'ABCDE-FGHJK', name: 'Anička' })
  // The child's class, the tasks and the overview load for them.
  expect(w.text()).toContain('Grade 3')
  expect(mocked.parentSummary).toHaveBeenCalledWith('ABCDE-FGHJK', 7)
})

it('the code field upper-cases and puts the dash in as it is typed', async () => {
  const { w } = await mountAt()
  const field = w.find('#sa-parent-code')
  await field.setValue('sv70f')
  expect((field.element as HTMLInputElement).value).toBe('SV70F')
  await field.setValue('sv70f1jd04')
  expect((field.element as HTMLInputElement).value).toBe('SV70F-1JD04')
  await submitFormOf(w, '#sa-parent-code')
  expect(mocked.parentChild).toHaveBeenCalledWith('SV70F-1JD04')
})

it("refuses the child's own learning code without asking the server", async () => {
  const { w } = await mountAt()
  await w.find('#sa-parent-code').setValue('K7QF-2M9X')
  await submitFormOf(w, '#sa-parent-code')
  expect(mocked.parentChild).not.toHaveBeenCalled()
  expect(w.find('#sa-parent-code-err').text()).toBe(t('parent.resume_code_given', { overview: t('parent.title') }))
  expect(useParentStore().children).toHaveLength(0)
})

it('an unknown code says to check it', async () => {
  mocked.parentChild.mockRejectedValue(new ApiError(401, 'Unknown parent code'))
  const { w } = await mountAt()
  await w.find('#sa-parent-code').setValue('ZZZZZ-ZZZZZ')
  await submitFormOf(w, '#sa-parent-code')
  expect(w.find('#sa-parent-code-err').text()).toBe(t('parent.not_found'))
})

it('gives a task and follows it until it is ready', async () => {
  follow()
  mocked.parentAssign.mockResolvedValue({
    decision: { type: 'proceed', request_id: 'r1', mode: 'test', intent: {} },
    assignment: task(),
  })
  const { w } = await mountAt()
  expect(w.text()).toContain(t('parent.tasks_empty'))
  await button(w, t('parent.give')).trigger('click')
  await flushPromises()
  const textarea = w.find('textarea')
  expect(document.activeElement).toBe(textarea.element)
  await textarea.setValue('násobilka 7')
  await w.find('input[type="radio"][value="test"]').setValue(true)
  await submitFormOf(w, 'textarea')
  expect(mocked.parentAssign).toHaveBeenCalledWith('ABCDE-FGHJK', 'násobilka 7', 'test')
  expect(w.find('textarea').exists()).toBe(false) // the composer closes
  expect(w.text()).toContain(t('parent.status.preparing'))

  mocked.parentAssignments.mockResolvedValue([task({ status: 'ready' })])
  await vi.advanceTimersByTimeAsync(5_000)
  await flushPromises()
  expect(w.text()).toContain(t('parent.status.ready'))
})

it('"Practise" is offered only on a topic worth practising, and makes a quiz task', async () => {
  follow()
  const { w } = await mountAt()
  const practise = w.findAll('button').filter((b) => b.text().trim() === t('parent.practise'))
  expect(practise).toHaveLength(1) // Zlomky — not the confident topic
  await practise[0].trigger('click')
  await flushPromises()
  expect((w.find('textarea').element as HTMLTextAreaElement).value).toBe('Zlomky')
  expect((w.find('input[type="radio"][value="test"]').element as HTMLInputElement).checked).toBe(true)
  // On the parent's phone the review is not started from here.
  expect(w.text()).not.toContain(t('daily.cta'))
})

it('finished tasks fold away, and one can be given again', async () => {
  follow()
  mocked.parentAssignments.mockResolvedValue([
    task({ id: 1, status: 'ready' }),
    task({ id: 2, title: 'Zlomky', status: 'done', result: { correct: 4, total: 5 } }),
  ])
  const { w } = await mountAt()
  const folded = w.find('details.sa-alist__done')
  expect(folded.find('summary').text()).toBe(t('parent.done_group', { n: 1 }))
  expect(folded.attributes('open')).toBeUndefined()
  await pick(w, t('parent.more_for', { name: 'Zlomky' }), t('parent.assign_again'))
  expect((w.find('textarea').element as HTMLTextAreaElement).value).toBe('Zlomky')
})

it('a lesson the child marked finished part-way says how far they read', async () => {
  follow()
  mocked.parentAssignments.mockResolvedValue([
    task({ id: 3, title: 'Vyjmenovaná slova', mode: 'study', status: 'done',
      progress: { position: 2, total: 5, completed: true, last_active_at: null } }),
  ])
  const { w } = await mountAt()
  expect(w.find('details.sa-alist__done').text()).toContain(
    t('progress.marked_finished', { current: 2, total: 5 }),
  )
})

it('a clarifying question offers suggestions that refine the text', async () => {
  follow()
  mocked.parentAssign.mockResolvedValueOnce({
    decision: { type: 'clarify', request_id: 'x', question: 'Which tables?', suggestions: ['the 7s'] },
    assignment: null,
  })
  mocked.parentAssign.mockResolvedValueOnce({ decision: { type: 'proceed' }, assignment: task() })
  const { w } = await mountAt()
  await button(w, t('parent.give')).trigger('click')
  await flushPromises()
  await w.find('textarea').setValue('times tables')
  await submitFormOf(w, 'textarea')
  expect(w.text()).toContain('Which tables?')
  await button(w, 'the 7s').trigger('click')
  await flushPromises()
  expect(mocked.parentAssign).toHaveBeenLastCalledWith('ABCDE-FGHJK', 'times tables — the 7s', 'study')
})

it('says how many tasks may wait when there are too many', async () => {
  follow()
  mocked.parentAssign.mockRejectedValue(new ApiError(409, 'too_many_tasks'))
  const { w } = await mountAt()
  await button(w, t('parent.give')).trigger('click')
  await flushPromises()
  await w.find('textarea').setValue('more')
  await submitFormOf(w, 'textarea')
  expect(w.find('[role="alert"]').text()).toBe(t('parent.too_many', { n: MAX_OPEN_TASKS }))
})

it('prepares a school assignment that did not become a task by itself', async () => {
  follow()
  const connected: BakalariStatus = {
    connected: true, system: 'bakalari', school: 'bakalari.zs-example.cz', school_url: 'https://bakalari.zs-example.cz', state: 'ok',
    syncing: false, last_ok_at: new Date().toISOString(), prepared: 0,
    waiting: [{ key: 'homework:aa', kind: 'homework', subject: 'Fyzika', text: 'Písemka', mode: 'test',
      due_on: '2026-12-04', hold: 'vague' }],
  }
  mocked.parentBakalari.mockResolvedValueOnce(connected)
  const { w } = await mountAt()
  await w.find('.sa-bak__prepare').trigger('click')
  await flushPromises()
  // In the task form as the teacher wrote it, as the kind it would be, with what to add.
  const area = w.find('textarea')
  expect((area.element as HTMLTextAreaElement).value).toBe('Fyzika: Písemka')
  expect(document.activeElement).toBe(area.element)
  expect((w.find('input[type="radio"][value="test"]').element as HTMLInputElement).checked).toBe(true)
  expect(w.find('.sa-compose__from').text()).toContain(t('parent.bakalari.compose_from', { subject: 'Fyzika' }))
  expect(w.text()).toContain(t('parent.bakalari.compose_vague'))

  // Someone was quicker: says so, and shows what is there now.
  mocked.parentAssign.mockRejectedValueOnce(new ApiError(409, 'x', undefined, 'already_prepared'))
  await submitFormOf(w, 'textarea')
  expect(w.find('.sa-compose__error').text()).toBe(t('parent.bakalari.already_prepared'))

  await area.setValue('Fyzika: Písemka – hustota')
  mocked.parentAssign.mockResolvedValueOnce({
    decision: { type: 'proceed' }, assignment: task({ title: 'Hustota', origin: 'homework', due_on: '2026-12-04' }),
  })
  mocked.parentBakalari.mockResolvedValueOnce({ ...connected, prepared: 1, waiting: [] })
  await submitFormOf(w, 'textarea')
  expect(mocked.parentAssign).toHaveBeenLastCalledWith('ABCDE-FGHJK', 'Fyzika: Písemka – hustota', 'test', 'homework:aa')
  expect(w.find('textarea').exists()).toBe(false)
  expect(w.text()).toContain('Hustota')
  expect(w.find('.sa-bak__prepare').exists()).toBe(false)

  // A task given next is an ordinary one again.
  mocked.parentAssign.mockResolvedValueOnce({ decision: { type: 'proceed' }, assignment: task({ id: 2 }) })
  await button(w, t('parent.give')).trigger('click')
  await flushPromises()
  expect(w.find('.sa-compose__from').exists()).toBe(false)
  await w.find('textarea').setValue('násobilka')
  await submitFormOf(w, 'textarea')
  expect(mocked.parentAssign).toHaveBeenLastCalledWith('ABCDE-FGHJK', 'násobilka', 'study')
})

it('switches the overview to the last 30 days', async () => {
  const store = follow()
  const { w } = await mountAt()
  await w.find('input[type="radio"][value="30"]').setValue(true)
  await flushPromises()
  expect(mocked.parentSummary).toHaveBeenLastCalledWith('ABCDE-FGHJK', 30)
  expect(store.period).toBe(30)
  expect(w.text()).toContain(t('parents.of_days', { n: 2, total: 30 }))
})

it('a period switched while the page loads is the one shown', async () => {
  follow()
  let release: (s: ParentSummary) => void = () => {}
  mocked.parentSummary.mockImplementationOnce(() => new Promise((r) => (release = r)))
  const { w } = await mountAt()
  useParentStore().setPeriod(30) // switched before the first answer came
  release(summary(7))
  await flushPromises()
  expect(mocked.parentSummary).toHaveBeenLastCalledWith('ABCDE-FGHJK', 30)
  expect(w.text()).toContain(t('parents.of_days', { n: 2, total: 30 }))
})

it('says plainly when a code stopped working; the child is removed from this phone via "⋯"', async () => {
  const store = follow()
  mocked.parentChild.mockRejectedValue(new ApiError(401, 'Unknown parent code'))
  const { w } = await mountAt()
  expect(w.text()).toContain(t('parent.revoked_title'))
  expect(store.children[0].revoked).toBe(true)
  await pick(w, t('parent.more_for', { name: 'Anička' }), t('parent.remove_child'))
  await button(w, t('parent.remove_yes')).trigger('click')
  await flushPromises()
  expect(store.children).toHaveLength(0)
  expect(w.find('#sa-parent-code').exists()).toBe(true) // back to "add a child"
})

it('takes a task back after asking', async () => {
  follow()
  mocked.parentAssignments.mockResolvedValue([task({ status: 'ready' })])
  mocked.parentRemoveAssignment.mockResolvedValue(undefined)
  const { w } = await mountAt()
  await pick(w, t('parent.more_for', { name: 'Násobilka 7' }), t('parent.remove'))
  expect(mocked.parentRemoveAssignment).not.toHaveBeenCalled()
  expect(w.text()).toContain(t('parent.remove_confirm'))
  await w.find('.sa-alist__confirm').findAll('button')[0].trigger('click')
  await flushPromises()
  expect(mocked.parentRemoveAssignment).toHaveBeenCalledWith('ABCDE-FGHJK', 1)
  expect(w.text()).toContain(t('parent.tasks_empty'))
})

it("on the child's own device: its overview and the parent code, no tabs while that is all", async () => {
  setResumeCode('K7QF-2M9X')
  const { w } = await mountAt()
  expect(w.find('nav').exists()).toBe(false)
  expect(w.text()).toContain(t('parent_code.title'))
  expect(mocked.getSummary).toHaveBeenCalledWith(7)
  expect(mocked.parentSummary).not.toHaveBeenCalled()
  // The review can be started right here (it is the child's own device).
  expect(w.text()).toContain(t('daily.cta'))
  // Entering a parent code (a parent on a shared computer) is at the top, before this device's own code.
  const have = button(w, t('parent.have_code'))
  expect(have.element.closest('header')).not.toBeNull()
  await have.trigger('click')
  await flushPromises()
  expect(document.activeElement?.id).toBe('sa-parent-code')
  expect(w.text()).toContain(t('parent.add_step_1', { settings: t('a11y.settings'), overview: t('parent.title') }))
  // …and says where the code is when the child is already followed on another device.
  expect(w.text()).toContain(t('parent.add_from_other', { other: t('parent.other_device') }))
  await button(w, t('parent.add_cancel')).trigger('click')
  await flushPromises()
  expect(w.text()).toContain(t('parent_code.title'))
})

it("shows a followed child's code again, to follow them on a computer or another phone too", async () => {
  follow()
  const { w } = await mountAt()
  expect(w.find('.sa-pshare').exists()).toBe(false)
  await pick(w, t('parent.more_for', { name: 'Anička' }), t('parent.other_device'))
  expect(w.find('.sa-pshare__value').text()).toBe('ABCDE-FGHJK')
  const link = `${window.location.origin}/parent?code=ABCDE-FGHJK`
  expect(atob(w.find('.sa-pshare__qr img').attributes('src')!.split(',')[1])).toBe(link)
  expect(w.text()).toContain(window.location.host) // where to open it on the computer
  expect(document.activeElement?.id).toBe('sa-pview-share')
  await button(w, t('parent_code.copy')).trigger('click')
  await flushPromises()
  expect(writeClipboard).toHaveBeenCalledWith('ABCDE-FGHJK')
  await button(w, t('parent_code.share')).trigger('click')
  await flushPromises()
  expect(shareOrCopy).toHaveBeenCalledWith(expect.objectContaining({ url: link }))
  await button(w, t('common.done')).trigger('click')
  await flushPromises()
  expect(w.find('.sa-pshare').exists()).toBe(false)
})

it('a code that stopped working is not offered for another device', async () => {
  const store = follow()
  store.children[0].revoked = true
  const { w } = await mountAt()
  await w.find(`button[aria-label="${t('parent.more_for', { name: 'Anička' })}"]`).trigger('click')
  await flushPromises()
  expect(w.findAll('button').some((b) => b.text().trim() === t('parent.other_device'))).toBe(false)
})

it('tabs appear once there is more than one: this device and each child', async () => {
  setResumeCode('K7QF-2M9X')
  const store = follow()
  const { w } = await mountAt()
  const tabs = w.find('nav').findAll('button').map((b) => b.text().trim())
  expect(tabs).toEqual([t('parent.device_tab'), 'Anička', t('parent.add_another')])
  expect(w.text()).not.toContain(t('parent.have_code')) // the tabs carry it
  expect(w.find('h1').text()).toBe('Anička') // the remembered choice
  await button(w, t('parent.device_tab')).trigger('click')
  await flushPromises()
  expect(mocked.getSummary).toHaveBeenCalled()
  expect(store.selectedId).toBe('device') // remembered for next time
})
