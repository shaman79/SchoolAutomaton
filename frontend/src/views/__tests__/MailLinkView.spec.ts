/**
 * The links in parents' emails: the page posts the id and token from the URL fragment and says what
 * happened — confirmed, stopped, or that the link doesn't work (with no call for a link cut short).
 */
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi, type Mock } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return { ...actual, api: { mailLink: vi.fn() } }
})

import { i18n } from '@/i18n'
import { ApiError, api } from '@/lib/api'
import MailLinkView from '@/views/MailLinkView.vue'

import { makeRouter, stubDom } from './fixtures'

const mocked = api as unknown as Record<string, Mock>
const t = i18n.global.t

async function open(path: string) {
  const router = makeRouter()
  router.addRoute({ path: '/mail/:action(confirm|stop)', name: 'mail-link', component: MailLinkView })
  await router.push(path)
  await router.isReady()
  const w = mount({ template: '<RouterView />' }, { global: { plugins: [i18n, router] } })
  await flushPromises()
  return w
}

beforeEach(() => {
  stubDom()
  vi.clearAllMocks()
  i18n.global.locale.value = 'en'
})

it('confirms the address from the link', async () => {
  mocked.mailLink.mockResolvedValue(undefined)
  const w = await open('/mail/confirm#m=12&t=abc123')
  expect(mocked.mailLink).toHaveBeenCalledWith('confirm', { id: 12, token: 'abc123' })
  expect(w.find('h1').text()).toBe(t('mail_link.confirm_title'))
})

it('stops the emails from the link', async () => {
  mocked.mailLink.mockResolvedValue(undefined)
  const w = await open('/mail/stop#m=12&t=abc123')
  expect(mocked.mailLink).toHaveBeenCalledWith('stop', { id: 12, token: 'abc123' })
  expect(w.find('h1').text()).toBe(t('mail_link.stop_title'))
})

it('says a wrong or cut-short link does not work', async () => {
  mocked.mailLink.mockRejectedValue(new ApiError(404, 'Unknown link'))
  let w = await open('/mail/confirm#m=12&t=wrong')
  expect(w.find('h1').text()).toBe(t('mail_link.bad_title'))

  vi.clearAllMocks()
  w = await open('/mail/confirm#m=12')
  expect(mocked.mailLink).not.toHaveBeenCalled()
  expect(w.find('h1').text()).toBe(t('mail_link.bad_title'))
})

it('offers to try again when the server could not be reached', async () => {
  mocked.mailLink.mockRejectedValueOnce(new ApiError(502, 'Bad gateway')).mockResolvedValueOnce(undefined)
  const w = await open('/mail/stop#m=12&t=abc123')
  expect(w.find('h1').text()).toBe(t('mail_link.failed_title'))
  await w.findAll('button').find((b) => b.text().includes(t('common.retry')))!.trigger('click')
  await flushPromises()
  expect(w.find('h1').text()).toBe(t('mail_link.stop_title'))
})
