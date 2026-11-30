/** Typing a code: upper case and the dash put in for you, the caret left where the person typed. */
import { afterEach, describe, expect, it } from 'vitest'

import { applyCodeMask, codeKind, maskAnyCode, maskParentCode } from '@/lib/codes'

describe('maskParentCode', () => {
  it('puts the dash in once the second half starts, and stops at ten characters', () => {
    expect(maskParentCode('abcde')).toBe('ABCDE')
    expect(maskParentCode('abcdef')).toBe('ABCDE-F')
    expect(maskParentCode('abcdefghjk')).toBe('ABCDE-FGHJK')
    expect(maskParentCode('abcdefghjkmn')).toBe('ABCDE-FGHJK')
  })
  it('takes what was pasted however it was written', () => {
    expect(maskParentCode('  sv70f 1jd04 ')).toBe('SV70F-1JD04')
    expect(maskParentCode('SV70F--1JD04')).toBe('SV70F-1JD04')
    expect(maskParentCode('abcde-')).toBe('ABCDE') // a dash typed by hand before the second half
  })
  it('a pasted link gives its code', () => {
    expect(maskParentCode('https://schoolautomaton.example/parent?code=SV70F-1JD04')).toBe('SV70F-1JD04')
    expect(maskParentCode('https://x.example/parent?lang=cs&code=sv70f%2D1jd04#top')).toBe('SV70F-1JD04')
  })
  it("a learner's code typed here is still recognised as one", () => {
    expect(codeKind(maskParentCode('k7qf2m9x'))).toBe('resume')
  })
})

describe('maskAnyCode', () => {
  it("groups a learner's code 4-4, and a longer one as a parent code 5-5", () => {
    expect(maskAnyCode('k7qf')).toBe('K7QF')
    expect(maskAnyCode('k7qf2')).toBe('K7QF-2')
    expect(maskAnyCode('k7qf2m9x')).toBe('K7QF-2M9X')
    expect(maskAnyCode('sv70f1jd0')).toBe('SV70F-1JD0')
    expect(maskAnyCode('sv70f1jd04')).toBe('SV70F-1JD04')
    expect(codeKind(maskAnyCode('sv70f1jd04'))).toBe('parent')
  })
})

describe('applyCodeMask', () => {
  let input: HTMLInputElement
  afterEach(() => input?.remove())

  function typed(value: string, caret = value.length, composing = false) {
    input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    input.value = value
    input.setSelectionRange(caret, caret)
    return new InputEvent('input', { isComposing: composing })
  }
  function fire(e: Event) {
    input.dispatchEvent(e)
    return e
  }

  it('rewrites the field and keeps the caret at the end while typing on', () => {
    const e = fire(typed('abcdef'))
    expect(applyCodeMask(e, maskParentCode)).toBe('ABCDE-F')
    expect(input.value).toBe('ABCDE-F')
    expect(input.selectionStart).toBe(7)
  })
  it('a letter put in the middle leaves the caret right after it', () => {
    // "ABCDE-FGH" with the caret after "AB", then "x" typed
    const e = fire(typed('ABxCDE-FGH', 3))
    expect(applyCodeMask(e, maskParentCode)).toBe('ABXCD-EFGH')
    expect(input.selectionStart).toBe(3)
  })
  it('deleting the dash just steps over it', () => {
    // "ABCDE-F", backspace right after the dash
    const e = fire(typed('ABCDEF', 5))
    expect(applyCodeMask(e, maskParentCode)).toBe('ABCDE-F')
    expect(input.selectionStart).toBe(5)
  })
  it('leaves the field alone while a phone keyboard is still composing', () => {
    const e = fire(typed('abc', 3, true))
    expect(applyCodeMask(e, maskParentCode)).toBe('abc')
    expect(input.value).toBe('abc')
  })
})
