/**
 * 步驟 4 草稿表的純邏輯（不用 page；不需伺服器）：拆解備註白話化、「還沒算過」與「改過」、待處理定義、被擋原因分組。
 */
import { test, expect } from '@playwright/test'

import {
  groupBlocked, isChangedAfterCompute, isNeverComputed, isTodoRow, KNOWN_NOTES, noteKeys, pruneBlockedGroups, visibleIssues,
} from '../src/features/wi-workbench/drafts/logic'
import en from '../src/shared/i18n/resources/en'
import zhTW from '../src/shared/i18n/resources/zh-TW'

test('noteKeys：內部代碼隱藏、已知轉白話鍵、未知歸 other（去重、帶位置尾巴也認得）', () => {
  expect(noteKeys(['ai_candidate_preview'])).toEqual([])
  expect(noteKeys(['ai_unknown_code', 'ai_candidate_preview'])).toEqual([])
  expect(noteKeys(['text_invalid:object', 'text_invalid:from', 'blank_from_import'])).toEqual(['text_invalid', 'blank_from_import'])
  expect(noteKeys(['zzz', 'yyy:1', 'cycle_invalid'])).toEqual(['other', 'cycle_invalid'])
})

test('compute_stale：reason=never_computed 是還沒算，沒有 reason（舊版後端）當成改過', () => {
  const never = { code: 'compute_stale', severity: 'auto', detail: { reason: 'never_computed' } }
  const changed = { code: 'compute_stale', severity: 'auto', detail: {} }
  const old = { code: 'compute_stale', severity: 'auto' }
  expect([never, changed, old].map(isNeverComputed)).toEqual([true, false, false])
  expect([never, changed, old].map(isChangedAfterCompute)).toEqual([false, true, true])
  expect(visibleIssues([never, changed, { code: 'distance_missing', severity: 'block' }]).map(i => i.code)).toEqual(['compute_stale', 'distance_missing'])
})

test('isTodoRow：只有擋下確認的（block）才算待處理；自動與提示不算', () => {
  expect(isTodoRow({ issues: [{ code: 'compute_stale', severity: 'auto' }, { code: 'x', severity: 'hint' }] })).toBe(false)
  expect(isTodoRow({ issues: [{ code: 'distance_missing', severity: 'block' }] })).toBe(true)
  // 草稿因規則／匯入列變動被退回（stale_reason）：沒有 block 問題也算待處理
  expect(isTodoRow({ issues: [], stale_reason: 'rule_set_changed' })).toBe(true)
  expect(isTodoRow({ issues: [], stale_reason: null })).toBe(false)
})

test('groupBlocked：依問題碼分組、一列多個原因會出現在多組、順序固定、不認得的歸 other', () => {
  const g = groupBlocked([
    { row_id: 'r1', codes: ['distance_missing', 'object_not_zoned'] },
    { row_id: 'r2', codes: ['distance_missing'] },
    { row_id: 'r3', codes: ['parse_incomplete'] },
    { row_id: 'r4', codes: ['something_new'] },
    { row_id: 'r5' },
    { codes: ['distance_missing'] },
  ])
  expect(g).toEqual([
    { code: 'object_not_zoned', ids: ['r1'] },
    { code: 'distance_missing', ids: ['r1', 'r2'] },
    { code: 'parse_incomplete', ids: ['r3'] },
    { code: 'other', ids: ['r4', 'r5'] },
  ])
})

test('pruneBlockedGroups：已不再擋下的列從該組拿掉，組空了就不留；表上沒有的列也拿掉', () => {
  const groups = [
    { code: 'object_not_zoned', ids: ['r1', 'r2'] },
    { code: 'distance_missing', ids: ['r2', 'r3'] },
    { code: 'other', ids: ['r4'] },
  ]
  const blocked = (code: string) => ({ code, severity: 'block' })
  const rows = [
    { id: 'r1', issues: [{ code: 'compute_stale', severity: 'auto' }] },  // 歸區後不再擋
    { id: 'r2', issues: [blocked('distance_missing')] },                   // 只剩缺距離
    { id: 'r3', issues: [blocked('distance_missing')] },
    // r4 已不在表上
  ]
  expect(pruneBlockedGroups(groups, rows)).toEqual([{ code: 'distance_missing', ids: ['r2', 'r3'] }])
  expect(pruneBlockedGroups(groups, [])).toEqual([])
  // 不認得的擋下代碼歸 other
  expect(pruneBlockedGroups([{ code: 'other', ids: ['r9'] }], [{ id: 'r9', issues: [blocked('brand_new')] }]))
    .toEqual([{ code: 'other', ids: ['r9'] }])
})

test('KNOWN_NOTES 與兩語系的 workbench.drafts.note 鍵一一對得上（加代碼沒補翻譯、或多出沒用的鍵都會紅）', () => {
  const noteKeysOf = (res: unknown) => {
    const note = (res as { workbench: { drafts: { note: Record<string, string> } } }).workbench.drafts.note
    return Object.keys(note).sort()
  }
  const want = [...KNOWN_NOTES, 'other'].sort()
  expect(noteKeysOf(zhTW)).toEqual(want)
  expect(noteKeysOf(en)).toEqual(want)
})
