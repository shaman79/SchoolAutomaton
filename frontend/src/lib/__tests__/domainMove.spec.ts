import { beforeEach, describe, expect, it, vi } from 'vitest'

import { movedAddress, takeInMovedData } from '@/lib/domainMove'

const PUBLIC_URL = 'https://new.example'

/** Go to an address on this (jsdom's) domain. */
function openAt(address: string) {
  window.history.replaceState(null, '', address)
}

/** The new domain receives what an old one sent along. */
function arrive(data: unknown) {
  openAt(`/#${new URLSearchParams({ moved: JSON.stringify(data) })}`)
  takeInMovedData()
}

beforeEach(() => {
  localStorage.clear()
  openAt('/')
})

describe('moving to the public URL', () => {
  it('opens the same page there with the saved data, but not the admin login', () => {
    const parent = JSON.stringify({ children: [{ id: 'a', code: 'ABCDE-FGHJK', name: 'Anička' }] })
    localStorage.setItem('sa_resume_code', 'K7QF-2M9X')
    localStorage.setItem('parent', parent)
    localStorage.setItem('prefs', '{"theme":"dark"}')
    localStorage.setItem('sa_admin_token', 'jwt')
    openAt('/parent?code=ABCDE-FGHJK')

    const target = new URL(movedAddress(PUBLIC_URL)!)
    expect(target.origin).toBe(PUBLIC_URL)
    expect(target.pathname + target.search).toBe('/parent?code=ABCDE-FGHJK')

    // The new domain starts with nothing saved.
    localStorage.clear()
    openAt(target.pathname + target.search + target.hash)
    takeInMovedData()
    expect(localStorage.getItem('sa_resume_code')).toBe('K7QF-2M9X')
    expect(localStorage.getItem('parent')).toBe(parent)
    expect(localStorage.getItem('prefs')).toBe('{"theme":"dark"}')
    expect(localStorage.getItem('sa_admin_token')).toBeNull()
    // The data leaves the address bar; the page stays.
    expect(window.location.hash).toBe('')
    expect(window.location.pathname + window.location.search).toBe('/parent?code=ABCDE-FGHJK')
  })

  it('stays when the app already runs on the public URL', () => {
    expect(movedAddress(window.location.origin)).toBeNull()
  })
})

describe('taking in moved data', () => {
  it('never replaces what the device already keeps here', () => {
    localStorage.setItem('sa_resume_code', 'AAAA-BBBB')
    arrive({ sa_resume_code: 'K7QF-2M9X', prefs: '{"theme":"dark"}' })
    expect(localStorage.getItem('sa_resume_code')).toBe('AAAA-BBBB')
    expect(localStorage.getItem('prefs')).toBe('{"theme":"dark"}')
  })

  it('takes data in only once: a learner forgotten here does not come back', () => {
    arrive({ sa_resume_code: 'K7QF-2M9X' })
    localStorage.removeItem('sa_resume_code')
    arrive({ sa_resume_code: 'K7QF-2M9X' })
    expect(localStorage.getItem('sa_resume_code')).toBeNull()
  })

  it('ignores data the app would not send, and still takes in a real move later', () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    arrive({ sa_resume_code: 'NOPE', prefs: '{"theme":"dark"}' })
    expect(localStorage.getItem('prefs')).toBeNull()
    expect(window.location.hash).toBe('')

    arrive({ sa_resume_code: 'K7QF-2M9X' })
    expect(localStorage.getItem('sa_resume_code')).toBe('K7QF-2M9X')
  })
})
