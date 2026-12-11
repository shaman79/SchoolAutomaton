/**
 * Emails about a followed child, on the parent's device: add an address (it waits for its
 * confirmation link, in this screen's language and this device's time zone), choose which emails it
 * gets, remove it — every failure in words, a code that stopped working reported as revoked.
 */
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi, type Mock } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    api: { parentMails: vi.fn(), parentAddMail: vi.fn(), parentChangeMail: vi.fn(), parentRemoveMail: vi.fn() },
  }
})

import ParentMailCard from '@/components/parents/ParentMailCard.vue'
import { i18n } from '@/i18n'
import { ApiError, api } from '@/lib/api'
import type { ParentMail } from '@/types/session'
import { clearToasts, stubDom, toastTexts } from '@/views/__tests__/fixtures'

const mocked = api as unknown as Record<string, Mock>
const t = i18n.global.t
const CODE = 'ABCDE-FGHJK'

function mail(over: Partial<ParentMail> = {}): ParentMail {
  return { id: 1, address: 'mama@example.cz', confirmed: true, weekly: true, evening: false, ...over }
}

async function render() {
  const w = mount(ParentMailCard, { props: { code: CODE }, global: { plugins: [i18n] } })
  await flushPromises()
  return w
}
const button = (w: ReturnType<typeof mount>, key: string) => w.findAll('button').find((b) => b.text() === t(key))

beforeEach(() => {
  stubDom()
  vi.clearAllMocks()
  clearToasts()
  i18n.global.locale.value = 'cs'
})

it('adds an address, which waits for its confirmation link', async () => {
  mocked.parentMails.mockResolvedValue([mail()])
  mocked.parentAddMail.mockResolvedValue(mail({ id: 2, address: 'tata@example.cz', confirmed: false, evening: true }))
  const w = await render()
  expect(w.text()).toContain('mama@example.cz')
  expect(w.text()).toContain(t('parent.mail.confirmed'))
  // With an address there, the intro and the form fold behind "Add another address".
  expect(w.text()).not.toContain(t('parent.mail.intro'))
  expect(w.find('form').exists()).toBe(false)

  await button(w, 'parent.mail.add_another')!.trigger('click')
  await w.find('input[type="email"]').setValue(' tata@example.cz ')
  await w.findAll('form input[type="checkbox"]')[1].setValue(true)
  await w.find('form').trigger('submit')
  await flushPromises()

  expect(mocked.parentAddMail).toHaveBeenCalledWith(CODE, {
    address: 'tata@example.cz',
    language: 'cs',
    time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    weekly: true,
    evening: true,
  })
  expect(w.text()).toContain(t('parent.mail.waiting'))
  expect(button(w, 'parent.mail.send_again')).toBeTruthy()
  expect(toastTexts()).toContain(t('parent.mail.sent', { address: 'tata@example.cz' }))
  expect(w.find('form').exists()).toBe(false)
  await button(w, 'parent.mail.add_another')!.trigger('click')
  expect((w.find('input[type="email"]').element as HTMLInputElement).value).toBe('')
})

it('says in words what stands in the way of adding one', async () => {
  mocked.parentMails.mockResolvedValue([])
  mocked.parentAddMail.mockRejectedValue(new ApiError(429, 'wait', undefined, 'wait'))
  const w = await render()
  await w.find('input[type="email"]').setValue('tata@example.cz')
  await w.find('form').trigger('submit')
  await flushPromises()
  expect(w.find('[role="alert"]').text()).toBe(t('parent.mail.err.wait'))
})

it('changes which emails an address gets, and puts the box back when that fails', async () => {
  mocked.parentMails.mockResolvedValue([mail()])
  mocked.parentChangeMail.mockResolvedValueOnce(mail({ evening: true }))
  mocked.parentChangeMail.mockRejectedValueOnce(new ApiError(500, 'boom'))
  const w = await render()
  const evening = () => w.findAll('li input[type="checkbox"]')[1]

  await evening().setValue(true)
  await flushPromises()
  expect(mocked.parentChangeMail).toHaveBeenLastCalledWith(CODE, 1, { weekly: true, evening: true })
  expect((evening().element as HTMLInputElement).checked).toBe(true)

  await evening().setValue(false)
  await flushPromises()
  expect((evening().element as HTMLInputElement).checked).toBe(true)
  expect(toastTexts().length).toBe(1)
})

it('removes an address', async () => {
  mocked.parentMails.mockResolvedValue([mail()])
  mocked.parentRemoveMail.mockResolvedValue(undefined)
  const w = await render()
  await button(w, 'parent.mail.remove')!.trigger('click')
  await flushPromises()
  expect(mocked.parentRemoveMail).toHaveBeenCalledWith(CODE, 1)
  expect(w.text()).not.toContain('mama@example.cz')
})

it('reports a parent code that stopped working', async () => {
  mocked.parentMails.mockRejectedValue(new ApiError(401, 'Unknown parent code'))
  const w = await render()
  expect(w.emitted('revoked')).toHaveLength(1)
  expect(w.text()).toContain(t('parent.mail.load_error'))
})
