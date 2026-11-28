/**
 * The school's Bakaláři on the parent's device: connect (find the school, sign in — the password is
 * never kept in the form after a try), see it being read and when it was, sign in again when the
 * school stops accepting it, disconnect only after an inline "are you sure".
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
import type { BakalariStatus } from '@/types/session'
import { clearToasts, stubDom } from '@/views/__tests__/fixtures'

const mocked = api as unknown as Record<string, Mock>
const t = i18n.global.t
const OFF: BakalariStatus = {
  connected: false, school: null, school_url: null, state: null, syncing: false, last_ok_at: null,
  prepared: 0, skipped: 0,
}
const ON: BakalariStatus = {
  connected: true, school: 'bakalari.zs-example.cz', school_url: 'https://bakalari.zs-example.cz',
  state: 'ok', syncing: false, last_ok_at: new Date().toISOString(), prepared: 3, skipped: 1,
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
  mocked.parentBakalariConnect.mockResolvedValue({ ...ON, syncing: true, last_ok_at: null, prepared: 0, skipped: 0 })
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
    school_url: 'https://bakalari.zs-example.cz', username: 'jana', password: 'heslo',
  })
  expect(w.find('form').exists()).toBe(false)
  expect(w.text()).toContain(t('parent.bakalari.syncing'))

  // Re-read while it runs; when it ends the view is told to refresh its tasks.
  mocked.parentBakalari.mockResolvedValueOnce(ON)
  await vi.advanceTimersByTimeAsync(4_100)
  await flushPromises()
  expect(w.emitted('synced')).toHaveLength(1)
  expect(w.text()).toContain(t('parent.bakalari.prepared', { n: 3 }))
  expect(w.text()).toContain(t('parent.bakalari.skipped', { n: 1 }))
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
