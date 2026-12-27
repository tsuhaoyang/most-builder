/**
 * Excel 匯入欄位自動辨識：純邏輯測試（不用 page；不需伺服器）。
 */
import { test, expect } from '@playwright/test'

import { guessColumnMap, guessTimeUnit, normalizeHeader } from '../src/features/import/columnGuess'

const ALL = ['description', 'part_no', 'hand', 'seconds', 'quantity', 'element_class', 'notes', 'wi_group']

test('英文表頭：Operation／Time(s)／Qty', () => {
  expect(guessColumnMap(['Operation', 'Time(s)', 'Qty'], ALL)).toEqual({ description: 0, seconds: 1, quantity: 2 })
  expect(guessColumnMap(['Work Instruction', 'Seconds', 'Quantity', 'Hand', 'P/N', 'Remark', 'WI Group', 'Element Class'], ALL))
    .toEqual({ description: 0, seconds: 1, quantity: 2, hand: 3, part_no: 4, notes: 5, wi_group: 6, element_class: 7 })
})

test('中文表頭', () => {
  expect(guessColumnMap(['作業內容', '工時', '次數', '左右手', '料號', '備註', '作業群組', '類別'], ALL))
    .toEqual({ description: 0, seconds: 1, quantity: 2, hand: 3, part_no: 4, notes: 5, wi_group: 6, element_class: 7 })
})

test('大小寫、空白、標點與全半形變化', () => {
  expect(normalizeHeader('  Ｔｉｍｅ （Ｓ） ')).toBe('times')
  expect(guessColumnMap(['  OPERATION ', 'ＴＩＭＥ(ｓ)', 'q t y'], ALL)).toEqual({ description: 0, seconds: 1, quantity: 2 })
  expect(guessColumnMap(['Part No.', 'p／n：'], ['part_no'])).toEqual({})  // 兩欄都命中 part_no → 不猜
  expect(guessColumnMap(['Part_No.'], ALL)).toEqual({ part_no: 0 })
  expect(guessColumnMap(['作業內容（中文）', 'Qty (pcs)'], ALL)).toEqual({ description: 0, quantity: 1 })  // 括號內容不參與比對
})

test('同一目標命中多欄：不猜', () => {
  expect(guessColumnMap(['Qty', 'Quantity', 'Operation'], ALL)).toEqual({ description: 2 })
  expect(guessColumnMap(['Time', 'Seconds'], ALL)).toEqual({})
})

test('同一目標命中多欄（Element／Class）：不猜', () => {
  expect(guessColumnMap(['Element', 'Class'], ALL)).toEqual({})  // 兩欄都命中 element_class
  expect(guessColumnMap(['Element'], ALL)).toEqual({ element_class: 0 })
})

test('沒命中留空；「頻率」不對應數量；不在目標清單的欄位不猜', () => {
  expect(guessColumnMap(['頻率', 'Foo', '', null, undefined, 42], ALL)).toEqual({})
  expect(guessColumnMap(['Operation', 'Qty'], ['description'])).toEqual({ description: 0 })
  expect(guessColumnMap([], ALL)).toEqual({})
})

test('time_unit：只有明確線索才建議', () => {
  expect(guessTimeUnit('Time(s)')).toBe('sec')
  expect(guessTimeUnit('工時（秒）')).toBe('sec')
  expect(guessTimeUnit('Time sec')).toBe('sec')
  expect(guessTimeUnit('Time (min)')).toBe('min')
  expect(guessTimeUnit('工時(分)')).toBe('min')
  expect(guessTimeUnit('Time')).toBeNull()
  expect(guessTimeUnit('工時')).toBeNull()
  expect(guessTimeUnit('秒/分')).toBeNull()  // 兩種線索都有 → 不猜
  expect(guessTimeUnit(undefined)).toBeNull()
})
