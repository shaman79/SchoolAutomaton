/**
 * The child's school system (Bakaláři or Edookit) on the parent's device: connect (find the school, sign in — the password is
 * never kept in the form after a try), see it being read and when it was, sign in again when the
 * school stops accepting it, disconnect only after an inline "are you sure" — and what was read but
 * isn't a task, with why, to be prepared by hand.
 */
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi, type Mock } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    api: {
      parentBakalari: vi.fn(),
      parentBakalariConnect: vi.fn(),
      parentBakalariSync: vi.fn(),
      parentBakalariDisconnect: vi.fn(),
      parentBakalariSchools: vi.fn(),
    },
  }
})

import BakalariCard from '@/components/parents/BakalariCard.vue'
import { i18n } from '@/i18n'
import { ApiError, api } from '@/lib/api'
import type { BakalariStatus, BakalariWaiting } from '@/types/session'
import { clearToasts, stubDom } from '@/views/__tests__/fixtures'

const mocked = api as unknown as Record<string, Mock>
const t = i18n.global.t
const OFF: BakalariStatus = {
  connected: false, system: null, school: null, school_url: null, state: null, syncing: false, last_ok_at: null,
  prepared: 0, waiting: null,
}
const ON: BakalariStatus = {
  connected: true, system: 'bakalari', school: 'bakalari.zs-example.cz', school_url: 'https://bakalari.zs-example.cz',
  state: 'ok', syncing: false, last_ok_at: new Date().toISOString(), prepared: 3, waiting: [],
}
const EDOOKIT: BakalariStatus = {
  ...ON, system: 'edookit', school: 'zs-example.edookit.net', school_url: 'https://zs-example.edookit.net',
}
function item(over: Partial<BakalariWaiting> = {}): BakalariWaiting {
  return { key: 'homework:aa', kind: 'homework', subject: 'Fyzika', text: 'Písemka', mode: 'test', due_on: null, hold: 'vague', ...over }
}

async function render() {
  const w = mount(BakalariCard, { props: { code: 'ABCDE-FGHJK' }, global: { plugins: [i18n] }, attachTo: document.body })
  await flushPromises()
  return w
}
const button = (w: ReturnType<typeof mount>, text: string) => w.findAll('button').find((b) => b.text() === text)

beforeEach(() => {
  stubDom()
  vi.clearAllMocks()
  clearToasts()
})
afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

it('finds the school, signs in, and shows it being read until it is done', async () => {
  vi.useFakeTimers()
  mocked.parentBakalari.mockResolvedValueOnce(OFF)
  mocked.parentBakalariSchools.mockResolvedValue([
    { name: 'ZŠ Example', town: 'Plzeň', url: 'https://bakalari.zs-example.cz' },
  ])
  mocked.parentBakalariConnect.mockResolvedValue({ ...ON, syncing: true, last_ok_at: null, prepared: 0, waiting: null })
  const w = await render()
  expect(w.text()).toContain(t('parent.bakalari.intro'))
  await button(w, t('parent.bakalari.connect'))!.trigger('click')

  await w.find('input[autocomplete="address-level2"]').setValue('plzen')
  await button(w, t('parent.bakalari.search'))!.trigger('click')
  await flushPromises()
  expect(mocked.parentBakalariSchools).toHaveBeenCalledWith('ABCDE-FGHJK', 'plzen')
  await w.find('.sa-bak__pick').trigger('click')
  expect(w.find('.sa-bak__school-name').text()).toBe('ZŠ Example')

  await w.find('input[autocomplete="username"]').setValue('jana')
  await w.find('input[type="password"]').setValue('heslo')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(mocked.parentBakalariConnect).toHaveBeenCalledWith('ABCDE-FGHJK', {
    system: 'bakalari', school_url: 'https://bakalari.zs-example.cz', username: 'jana', password: 'heslo',
  })
  expect(w.find('form').exists()).toBe(false)
  expect(w.text()).toContain(t('parent.bakalari.syncing'))

  // Re-read while it runs; when it ends the view is told to refresh its tasks.
  mocked.parentBakalari.mockResolvedValueOnce(ON)
  await vi.advanceTimersByTimeAsync(4_100)
  await flushPromises()
  expect(w.emitted('synced')).toHaveLength(1)
  expect(w.text()).toContain(t('parent.bakalari.prepared', { n: 3 }))
  expect(w.find('.sa-bak__group').exists()).toBe(false) // everything became a task
})

it('says a wrong password in words — never treats it as a revoked parent code', async () => {
  mocked.parentBakalari.mockResolvedValue(OFF)
  mocked.parentBakalariConnect.mockRejectedValue(new ApiError(400, 'x', undefined, 'bakalari_login_failed'))
  const w = await render()
  await button(w, t('parent.bakalari.connect'))!.trigger('click')
  await button(w, t('parent.bakalari.manual'))!.trigger('click')
  await w.find('input[type="url"]').setValue('bakalari.zs-example.cz')
  await w.find('input[autocomplete="username"]').setValue('jana')
  await w.find('input[type="password"]').setValue('spatne')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(w.find('[role="alert"]').text()).toBe(t('parent.bakalari.err.login_failed'))
  expect((w.find('input[type="password"]').element as HTMLInputElement).value).toBe('')
  expect(w.emitted('revoked')).toBeUndefined()
})

it('asks to sign in again with the school filled in', async () => {
  mocked.parentBakalari.mockResolvedValue({ ...ON, state: 'login_needed' })
  const w = await render()
  expect(w.text()).toContain(t('parent.bakalari.login_needed_title'))
  expect(button(w, t('parent.bakalari.sync_now'))).toBeUndefined()
  await button(w, t('parent.bakalari.relogin'))!.trigger('click')
  expect(w.find('.sa-bak__school-name').text()).toBe('bakalari.zs-example.cz')
  expect(document.activeElement).toBe(w.find('input[autocomplete="username"]').element)
})

it('disconnects only after asking', async () => {
  mocked.parentBakalari.mockResolvedValue(ON)
  mocked.parentBakalariDisconnect.mockResolvedValue(undefined)
  const w = await render()
  await button(w, t('parent.bakalari.disconnect'))!.trigger('click')
  expect(mocked.parentBakalariDisconnect).not.toHaveBeenCalled()
  expect(w.text()).toContain(t('parent.bakalari.disconnect_confirm'))
  await button(w, t('parent.bakalari.disconnect'))!.trigger('click')
  await flushPromises()
  expect(mocked.parentBakalariDisconnect).toHaveBeenCalledWith('ABCDE-FGHJK')
  expect(w.text()).toContain(t('parent.bakalari.intro'))
})

it('a parent code that stopped working is passed up', async () => {
  mocked.parentBakalari.mockRejectedValue(new ApiError(401, 'Unknown parent code'))
  const w = await render()
  expect(w.emitted('revoked')).toHaveLength(1)
})

it('shows what is not a task, why, and hands it over to be prepared', async () => {
  const brief = item()
  mocked.parentBakalari.mockResolvedValue({
    ...ON,
    waiting: [
      brief,
      item({ key: 'homework:bb', subject: 'Matematika', text: 'Zlomky', mode: 'study', hold: 'full' }),
      item({ key: 'mark:cc', kind: 'mark', subject: 'Český jazyk', text: 'Slovní druhy', hold: 'budget' }),
      item({ key: 'homework:dd', subject: 'Třídnická hodina', text: 'Přinést 50 Kč', hold: 'unsuitable' }),
      item({ key: 'homework:ee', subject: '', text: '', hold: 'done' }),
    ],
  })
  const w = await render()
  const main = w.find('[data-group="waiting"]')
  expect(main.find('h3').text()).toBe(t('parent.bakalari.group_waiting', { n: 3 }))
  for (const hold of ['vague', 'full', 'budget']) {
    expect(main.find(`[data-hold="${hold}"]`).text()).toContain(t(`parent.bakalari.hold.${hold}`))
  }
  expect(main.find('[data-hold="vague"]').text()).toContain('Písemka')
  expect(main.find('[data-hold="budget"]').text()).toContain(t('parent.bakalari.item_mark'))
  expect(main.find('[data-hold="budget"] button').exists()).toBe(false) // it couldn't be prepared today

  // What is set aside for a reason is folded, but there.
  const aside = w.find('details[data-group="aside"]')
  expect(aside.attributes('open')).toBeUndefined()
  expect(aside.find('summary').text()).toBe(t('parent.bakalari.group_aside', { n: 2 }))
  expect(aside.findAll('button')).toHaveLength(2)
  expect(aside.find('[data-hold="done"]').text()).toContain(t('parent.bakalari.item_no_text'))

  await main.find('[data-hold="vague"] button').trigger('click')
  expect(w.emitted('prepare')).toEqual([[brief]])

  // Prepared: gone from the list once the view says so.
  mocked.parentBakalari.mockResolvedValue({ ...ON, waiting: [] })
  await (w.vm as unknown as { refresh: () => Promise<void> }).refresh()
  await flushPromises()
  expect(w.find('.sa-bak__group').exists()).toBe(false)
})

it('nothing can be prepared by hand while a read is preparing things itself', async () => {
  mocked.parentBakalari.mockResolvedValue({ ...ON, syncing: true, waiting: [item({ hold: 'next' })] })
  const w = await render()
  expect(w.find('.sa-bak__prepare').attributes('disabled')).toBeDefined()
  expect(w.find('.sa-bak__why').exists()).toBe(false)
  w.unmount()
})

it('reads again by itself when nothing is known of the last read', async () => {
  mocked.parentBakalari.mockResolvedValueOnce({ ...ON, waiting: null })
  mocked.parentBakalariSync.mockResolvedValue({ ...ON, syncing: true, waiting: null })
  const w = await render()
  expect(mocked.parentBakalariSync).toHaveBeenCalledTimes(1)
  expect(w.text()).toContain(t('parent.bakalari.syncing'))
  w.unmount()
  // Known (even if empty), signed out or not connected: nothing to read.
  for (const s of [{ ...ON, waiting: [] }, { ...ON, state: 'login_needed' as const, waiting: null }, OFF]) {
    mocked.parentBakalari.mockResolvedValueOnce(s)
    ;(await render()).unmount()
  }
  expect(mocked.parentBakalariSync).toHaveBeenCalledTimes(1)
})

it('connects Edookit by the address alone, and speaks about Edookit from then on', async () => {
  mocked.parentBakalari.mockResolvedValue(OFF)
  mocked.parentBakalariConnect.mockResolvedValue(EDOOKIT)
  const w = await render()
  expect(w.find('h2').text()).toBe(t('parent.bakalari.title_choose'))
  await button(w, t('parent.edookit.connect'))!.trigger('click')
  await flushPromises()
  expect(w.find('h2').text()).toBe('Edookit')
  // No directory of schools to search: straight to the address. A bare name is fine, so not type="url".
  expect(w.find('input[autocomplete="address-level2"]').exists()).toBe(false)
  expect(button(w, t('parent.bakalari.find_school'))).toBeUndefined()
  const address = w.find('input[autocomplete="url"]')
  expect(address.attributes('type')).toBe('text')
  expect(document.activeElement).toBe(address.element)
  expect(w.text()).toContain(t('parent.edookit.username_hint'))
  expect(w.text()).toContain(t('parent.edookit.privacy'))

  await address.setValue('zs-example')
  await w.find('input[autocomplete="username"]').setValue('jana')
  await w.find('input[type="password"]').setValue('heslo')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(mocked.parentBakalariConnect).toHaveBeenCalledWith('ABCDE-FGHJK', {
    system: 'edookit', school_url: 'zs-example', username: 'jana', password: 'heslo',
  })
  expect(w.find('h2').text()).toBe('Edookit')
  await button(w, t('parent.bakalari.disconnect'))!.trigger('click')
  expect(w.text()).toContain(t('parent.edookit.disconnect_confirm'))

  // Disconnected: either system can be connected again, each with its own form.
  await button(w, t('parent.bakalari.disconnect'))!.trigger('click')
  await flushPromises()
  expect(w.find('h2').text()).toBe(t('parent.bakalari.title_choose'))
  await button(w, t('parent.bakalari.connect'))!.trigger('click')
  expect(w.find('input[autocomplete="address-level2"]').exists()).toBe(true)
  expect((w.find('input[autocomplete="username"]').element as HTMLInputElement).value).toBe('')
})

it('an ended Edookit sign-in is renewed for the same school; what went wrong is said in its words', async () => {
  mocked.parentBakalari.mockResolvedValue({ ...EDOOKIT, state: 'login_needed' })
  const w = await render()
  expect(w.text()).toContain(t('parent.edookit.login_needed'))
  await button(w, t('parent.bakalari.relogin'))!.trigger('click')
  await flushPromises()
  expect(w.find('.sa-bak__school-name').text()).toBe('zs-example.edookit.net')
  for (const [detail, key] of [
    ['bakalari_login_failed', 'parent.edookit.err.login_failed'],
    ['bakalari_extra_step', 'parent.bakalari.err.extra_step'],
    ['bakalari_unreachable', 'parent.edookit.err.unreachable'],
  ]) {
    mocked.parentBakalariConnect.mockRejectedValueOnce(new ApiError(400, 'x', undefined, detail))
    await w.find('input[autocomplete="username"]').setValue('jana')
    await w.find('input[type="password"]').setValue('heslo')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('[role="alert"]').text()).toBe(t(key))
  }
  expect(mocked.parentBakalariConnect).toHaveBeenLastCalledWith('ABCDE-FGHJK', {
    system: 'edookit', school_url: 'https://zs-example.edookit.net', username: 'jana', password: 'heslo',
  })
  // Another school: the address again, not Bakaláři's search by town.
  await button(w, t('parent.bakalari.change_school'))!.trigger('click')
  await flushPromises()
  expect(document.activeElement).toBe(w.find('input[autocomplete="url"]').element)
})

it("shows a test at school, and what is probably a sibling's — both can be prepared by hand", async () => {
  const day = new Date()
  day.setDate(day.getDate() + 1)
  const tomorrow = [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
  const exam = item({ key: 'exam:aa', kind: 'exam', due_on: tomorrow, hold: 'other_class' })
  mocked.parentBakalari.mockResolvedValue({ ...EDOOKIT, waiting: [exam, item({ key: 'homework:bb', hold: 'done' })] })
  const w = await render()
  const row = w.find('[data-group="waiting"] [data-hold="other_class"]')
  expect(row.find('.sa-bak__item-title').text()).toContain('Fyzika · test tomorrow')
  expect(row.text()).toContain(t('parent.bakalari.hold.other_class'))
  await row.find('button').trigger('click')
  expect(w.emitted('prepare')).toEqual([[exam]])
  const aside = w.find('[data-group="aside"]')
  expect(aside.find('summary').text()).toBe(t('parent.edookit.group_aside', { n: 1 }))
  expect(aside.text()).toContain(t('parent.edookit.hold.done'))
})
