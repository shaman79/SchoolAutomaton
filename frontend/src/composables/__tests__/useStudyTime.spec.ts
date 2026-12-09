/**
 * Time spent learning, as the learner's device counts it: only while the page is visible and the
 * learner is busy (a tab left open counts nothing), sent about every 30 s, at once when the page is
 * hidden or the screen is left; time that couldn't be delivered goes with the next batch.
 */
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi, type Mock } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: { recordStudyTime: vi.fn(async () => undefined) },
  getResumeCode: () => 'ABCD-EFGH',
}))

import { useStudyTime } from '@/composables/useStudyTime'
import { api } from '@/lib/api'
import { ApiError, NETWORK_ERROR_STATUS } from '@/lib/apiError'

const record = api.recordStudyTime as unknown as Mock
let visibility: DocumentVisibilityState = 'visible'

function setVisibility(state: DocumentVisibilityState): void {
  visibility = state
  document.dispatchEvent(new Event('visibilitychange'))
}
function mountCounter(kind: 'lesson' | 'review', id: string | null) {
  return mount(defineComponent({ setup: () => (useStudyTime(kind, id), () => h('div')) }))
}
const sent = () => record.mock.calls.reduce((sum, [body]) => sum + body.seconds, 0)

beforeEach(() => {
  vi.useFakeTimers()
  record.mockReset()
  record.mockResolvedValue(undefined)
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })
  visibility = 'visible'
})
afterEach(() => vi.useRealTimers())

it('counts only while the learner is busy, and sends it in small batches', async () => {
  const w = mountCounter('lesson', 'req-1')
  document.dispatchEvent(new Event('pointerdown'))
  await vi.advanceTimersByTimeAsync(30_000)
  expect(record).toHaveBeenCalledWith({ kind: 'lesson', request_id: 'req-1', seconds: 30 }, false)
  // Nothing touched for 2 minutes: counting stops there, however long the page stays open.
  await vi.advanceTimersByTimeAsync(30 * 60_000)
  expect(sent()).toBe(120)
  w.unmount()
})

it('sends what was counted when the page is hidden, and counts nothing while it is', async () => {
  const w = mountCounter('review', null)
  document.dispatchEvent(new Event('keydown'))
  await vi.advanceTimersByTimeAsync(10_000)
  setVisibility('hidden')
  expect(record).toHaveBeenLastCalledWith({ kind: 'review', request_id: null, seconds: 10 }, true)
  await vi.advanceTimersByTimeAsync(60_000)
  expect(record).toHaveBeenCalledTimes(1)
  // Back on the page and leaving the screen: the rest is sent on the way out.
  setVisibility('visible')
  await vi.advanceTimersByTimeAsync(15_000)
  w.unmount()
  expect(record).toHaveBeenLastCalledWith({ kind: 'review', request_id: null, seconds: 15 }, true)
})

it('keeps time the server never got for the next batch, but not time it refused', async () => {
  const w = mountCounter('lesson', 'req-1')
  record.mockRejectedValueOnce(new ApiError(NETWORK_ERROR_STATUS, 'offline', 'network'))
  document.dispatchEvent(new Event('scroll'))
  await vi.advanceTimersByTimeAsync(30_000)
  document.dispatchEvent(new Event('scroll'))
  await vi.advanceTimersByTimeAsync(5_000)
  expect(record).toHaveBeenLastCalledWith({ kind: 'lesson', request_id: 'req-1', seconds: 35 }, false)

  record.mockRejectedValueOnce(new ApiError(404, 'Not found'))
  await vi.advanceTimersByTimeAsync(30_000)
  record.mockClear()
  document.dispatchEvent(new Event('scroll'))
  await vi.advanceTimersByTimeAsync(30_000)
  expect(record).toHaveBeenCalledWith({ kind: 'lesson', request_id: 'req-1', seconds: 30 }, false)
  w.unmount()
})
