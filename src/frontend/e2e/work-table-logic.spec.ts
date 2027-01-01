/**
 * 步驟 4 草稿表的純邏輯（不用 page；不需伺服器）：拆解備註白話化、「還沒算過」與「改過」、待處理定義、被擋原因分組。
 */
import { failuresOf, useWorkspace } from '../src/shared/workspace'
import { test, expect } from '@playwright/test'

import {
  adoptRepeatContent, canMarkNoDistance, decimal, draftNoDistanceInput, editorWouldSimplify, frequencyContent, objectCountHint, repeatSuggestionHint, replacedFrequency, sameCycle, isDistanceUnmarked, groupBlocked, isChangedAfterCompute, isNeverComputed, isBlockedRow, isTodoRow, KNOWN_NOTES, noteKeys, pruneBlockedGroups, quantityNote, visibleIssues,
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

test('isTodoRow：擋下確認的（block）或「建議看一下」的（五種提示）才算待處理；自動與其他提示不算', () => {
  expect(isTodoRow({ issues: [{ code: 'compute_stale', severity: 'auto' }, { code: 'x', severity: 'hint' }] })).toBe(false)
  expect(isTodoRow({ issues: [{ code: 'distance_missing', severity: 'block' }] })).toBe(true)
  // 草稿因規則／匯入列變動被退回（stale_reason）：沒有 block 問題也算待處理
  expect(isTodoRow({ issues: [], stale_reason: 'rule_set_changed' })).toBe(true)
  expect(isTodoRow({ issues: [], stale_reason: null })).toBe(false)
  // 五種審核提示（hint）都算待處理，但不是「被擋下」
  for (const code of ['ai_semantic_mismatch', 'ai_possible_duplicate', 'repeat_suggestion', 'object_count', 'multi_pickup']) {
    const r = { issues: [{ code, severity: 'hint' }] }
    expect(isTodoRow(r)).toBe(true)
    expect(isBlockedRow(r)).toBe(false)
  }
  // 同時有 block 與提示：仍是一列，被擋下
  const both = { issues: [{ code: 'distance_missing', severity: 'block' }, { code: 'object_count', severity: 'hint' }] }
  expect([isTodoRow(both), isBlockedRow(both)]).toEqual([true, true])
  expect(isBlockedRow({ issues: [], stale_reason: 'rule_set_changed' })).toBe(true)
})

test('sameCycle：只改格位裡的值也算改過；鍵的順序與 rule_set_code 不算', () => {
  const a = { seq: 'CM', rule_set_code: 'V1', g2: { g_code: 'g_pick_collect', modifiers: {} }, x4: { x_code: 'x_screw_fix' }, m3: { m_components: [{ verb_code: 'm_push' }] } }
  expect(sameCycle(a, { m3: a.m3, x4: a.x4, g2: { modifiers: {}, g_code: 'g_pick_collect' }, rule_set_code: 'V2', seq: 'CM' })).toBe(true)
  expect(sameCycle(a, { ...a, g2: { ...a.g2, g_code: 'g_pick_sel' } })).toBe(false)
  expect(sameCycle(a, { ...a, x4: { ...a.x4, repeat_count: 8 } })).toBe(false)
  expect(sameCycle(a, { ...a, m3: { m_components: [{ verb_code: 'm_pull' }] } })).toBe(false)
})

test('editorWouldSimplify：多個 M、超過兩個 P 附加、M／I 重複、人工指定值會被簡化；完整 dump 的預設鍵不算', () => {
  const slot = { repeat_count: null, manual_override: null }
  const cm = { seq: 'CM', a0: { ...slot, reach_cm: 5 }, g2: { ...slot, g_code: 'g_simple' }, a3: null, p5: null,
    m3: { ...slot, m_components: [{ verb_code: 'm_push' }] }, x4: { ...slot, x_code: 'x_none' }, i5: { ...slot, i_code: 'i_none' } }
  expect(editorWouldSimplify(null)).toBe(false)
  expect(editorWouldSimplify(cm)).toBe(false)
  expect(editorWouldSimplify({ ...cm, x4: { ...cm.x4, repeat_count: 8 }, m3: { ...cm.m3, repeat_count: 1 } })).toBe(false)  // X 重複編輯器放得下
  expect(editorWouldSimplify({ ...cm, m3: { ...cm.m3, m_components: [{}, {}] } })).toBe(true)
  expect(editorWouldSimplify({ ...cm, m3: { ...cm.m3, repeat_count: 3 } })).toBe(true)
  expect(editorWouldSimplify({ ...cm, i5: { ...cm.i5, repeat_count: 2 } })).toBe(true)
  expect(editorWouldSimplify({ ...cm, a0: { ...cm.a0, manual_override: { tmu: 6, reason: 'x' } } })).toBe(true)
  expect(editorWouldSimplify({ seq: 'GM', p5: { ...slot, p_addon_codes: ['a', 'b', 'c'] } })).toBe(true)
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
  // 缺距離、還等著重算：重算前不知道好了沒有，先留著
  const wait = [{ id: 'r2', issues: [{ code: 'compute_stale', severity: 'auto' }] }]
  expect(pruneBlockedGroups(groups, wait)).toEqual([{ code: 'distance_missing', ids: ['r2'] }])
  // 人已標「手動」或「此動作無距離」：算處理了，不必等重算；「已確認」是重算前的舊狀態，還是要等
  const marked = (distance_status: string | null, issues = wait[0].issues) => pruneBlockedGroups(groups, [{ id: 'r2', issues, distance_status }]).map(g => g.code)
  expect([marked('manual'), marked('not_applicable'), marked('confirmed'), marked(null)]).toEqual([[], [], ['distance_missing'], ['distance_missing']])
  expect(marked('not_applicable', [blocked('distance_missing')])).toEqual(['distance_missing'])  // 無效的無距離仍擋
  // 「手動」是系統上次計算標的（不是人標的）：還是要等重算
  const auto = (computed: string | null) => pruneBlockedGroups(groups, [{ id: 'r2', issues: wait[0].issues, distance_status: 'manual' }], new Map([['r2', computed]])).map(g => g.code)
  expect([auto('manual'), auto('confirmed'), auto(null)]).toEqual([['distance_missing'], [], []])
  // 不認得的擋下代碼歸 other
  expect(pruneBlockedGroups([{ code: 'other', ids: ['r9'] }], [{ id: 'r9', issues: [blocked('brand_new')] }]))
    .toEqual([{ code: 'other', ids: ['r9'] }])
})

test('離開後才失敗的通知：只顯示這一份工時表的；關掉也只清這一份', () => {
  const st = useWorkspace.getState()
  st.addRowFailure({ ws: 'a', id: 'r1', position: '1', reason: 'x' })
  st.addRowFailure({ ws: 'b', id: 'r1', position: '2', reason: 'y' })
  const shown = (ws: string) => failuresOf(useWorkspace.getState().rowFailures, ws).map(f => f.position)
  expect([shown('a'), shown('b'), shown('c')]).toEqual([['1'], ['2'], []])
  st.addRowFailure({ ws: 'a', id: 'r2', position: '3', reason: 'z' })
  st.clearRowFailures('a', 'r1')  // 那一列後來存成功：只清那一列
  expect([shown('a'), shown('b')]).toEqual([['3'], ['2']])
  st.clearRowFailures('a')
  expect([shown('a'), shown('b')]).toEqual([[], ['2']])
  st.clearRowFailures('b')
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

test('semanticCode 文案：兩語系的鍵一致（新增語意規則的 code 沒補翻譯會紅；後端對照見 test_ai_semantic_guard）', () => {
  const codesOf = (res: unknown) => Object.keys((res as { workbench: { drafts: { semanticCode: Record<string, { word: string; name: string }> } } })
    .workbench.drafts.semanticCode).sort()
  expect(codesOf(en)).toEqual(codesOf(zhTW))
  for (const res of [en, zhTW]) {
    const sc = (res as { workbench: { drafts: { semanticCode: Record<string, { word: string; name: string }> } } }).workbench.drafts.semanticCode
    for (const v of Object.values(sc)) expect(v.word && v.name).toBeTruthy()
  }
})

test('canMarkNoDistance（ADR-049 T4）：CM 原地動作可標；GM 要有「到哪裡」；沒寫類型當 GM', () => {
  expect(canMarkNoDistance({ seq: 'CM', to: null })).toBe(true)
  expect(canMarkNoDistance({ seq: 'CM', to: '' })).toBe(true)
  expect(canMarkNoDistance({ seq: 'GM', to: 'v-place' })).toBe(true)
  expect(canMarkNoDistance({ seq: 'GM', to: null })).toBe(false)
  expect(canMarkNoDistance({ seq: 'GM', to: '' })).toBe(false)
  expect(canMarkNoDistance({ seq: null, to: null })).toBe(false)
  expect(canMarkNoDistance({ to: 'v-place' })).toBe(true)
  // ADR-049 追記：to 是 hand 類詞彙（「到手」）仍算有目的地，系統不驗證詞彙類別（IE 明確聲明）
  expect(canMarkNoDistance({ seq: 'GM', to: 'v-hand' })).toBe(true)
})

test('isDistanceUnmarked：與後端 gate 同規則（沒狀態、或 GM＋無距離＋沒有 to 才算未標）', () => {
  const r = (distanceStatus: string | null, seq: string | null, to: string | null) => isDistanceUnmarked({ distanceStatus, seq, nv: { to } })
  expect(r(null, 'CM', null)).toBe(true)
  expect(r('manual', 'GM', null)).toBe(false)
  expect(r('confirmed', 'GM', null)).toBe(false)
  expect(r('not_applicable', 'GM', null)).toBe(true)
  expect(r('not_applicable', null, null)).toBe(true)
  expect(r('not_applicable', 'GM', 'v-place')).toBe(false)
  expect(r('not_applicable', 'GM', 'v-hand')).toBe(false)
  expect(r('not_applicable', 'CM', null)).toBe(false)
})

test('draftNoDistanceInput：從草稿內容取動作類型與「到哪裡」', () => {
  const d = (content: Record<string, unknown>) => ({ content }) as unknown as Parameters<typeof draftNoDistanceInput>[0]
  expect(draftNoDistanceInput(d({ cycle: { seq: 'CM' }, to_vocab_id: null }))).toEqual({ seq: 'CM', to: null })
  expect(draftNoDistanceInput(d({ cycle: { seq: 'GM' }, to_vocab_id: 'v1' }))).toEqual({ seq: 'GM', to: 'v1' })
  expect(canMarkNoDistance(draftNoDistanceInput(d({ cycle: { seq: 'GM' } })))).toBe(false)
})

test('「無距離」文案 zh-TW／en 都有、title 用白話定義', () => {
  const keys = (o: Record<string, unknown>, ks: string[]) => ks.reduce<unknown>((a, k) => (a as Record<string, unknown>)?.[k], o)
  for (const res of [zhTW, en] as unknown as Array<Record<string, unknown>>) {
    for (const path of [
      ['workbench', 'workRows', 'batchNoDistanceBlocked'], ['workbench', 'drawer', 'distanceNotApplicableTitle'],
      ['workbench', 'drawer', 'noDistanceBlocked'], ['workbench', 'distance', 'mark', 'notApplicableTitle'],
      ['workbench', 'distance', 'mark', 'needTo'],
    ]) expect(typeof keys(res, path), path.join('.')).toBe('string')
  }
  expect(keys(zhTW as unknown as Record<string, unknown>, ['workbench', 'drawer', 'distanceNotApplicableTitle']))
    .toBe('這個動作手不移動（原地操作），不需要算距離')
})

test('數量提示（ADR-049 A4）：採用改 X 格 repeat_count 並把 frequency 設回 1、改成這一句做 N 次只改 frequency；提示格式不對當沒有；兩個提示算待處理但不算被擋下', () => {
  const content = { frequency: 1, narrative: 'n', cycle: { seq: 'CM', x4: { x_code: 'x_screw_fix', x_seconds: 0 }, g2: { g_code: 'g' } } }
  const adopted = adoptRepeatContent(content, { n: 8, slot: 'x4', evidence: '' })
  expect(adopted).toEqual({ ...content, cycle: { ...content.cycle, x4: { x_code: 'x_screw_fix', x_seconds: 0, repeat_count: 8 } } })
  expect(content.cycle.x4).toEqual({ x_code: 'x_screw_fix', x_seconds: 0 })  // 不改原物件
  expect(adoptRepeatContent({ ...content, frequency: 16 }, { n: 8, slot: 'x4', evidence: '' })).toEqual(adopted)  // Excel 預填 16：不可以變成 16 × 8
  expect(frequencyContent(content, 8)).toEqual({ ...content, frequency: 8 })
  // 已有不同於 1 與 N 的次數：按鈕要寫明會被改掉；1、N、沒填都不用
  expect([12, 1, 8, undefined].map(frequency => replacedFrequency({ frequency }, 8))).toEqual([12, null, null, null])
  const noCode = [{ frequency: 1 }, { frequency: 1, cycle: {} }, { frequency: 1, cycle: { x4: { x_seconds: 0 } } }, { frequency: 1, cycle: { seq: 'GM', x4: null } }]
  for (const c of noCode) expect(adoptRepeatContent(c, { n: 3, slot: 'x4', evidence: '' })).toBe(c)  // 沒有 x_code：原樣回傳
  const rep = { code: 'repeat_suggestion', severity: 'hint', detail: { n: 8, slot: 'x4', evidence: '鎖 8 顆' } }
  const obj = { code: 'object_count', severity: 'hint', detail: { n: 4, advice: 'adopt', reason: null, screw_fix: false, frequency: 1, repeat: 1, evidence: ['一次拿 4 個'] } }
  expect(repeatSuggestionHint([rep])).toEqual({ n: 8, slot: 'x4', evidence: '鎖 8 顆' })
  expect(objectCountHint([obj])).toEqual(obj.detail)
  expect(repeatSuggestionHint([{ ...rep, detail: { n: 8, slot: 'a0' } }])).toBeNull()  // A 格禁用 repeat
  expect(repeatSuggestionHint([{ ...rep, detail: { n: 1, slot: 'x4' } }])).toBeNull()
  expect(objectCountHint([{ ...obj, detail: { n: 4, evidence: '一次拿 4 個' } }])).toBeNull()
  expect(repeatSuggestionHint([])).toBeNull()
  for (const i of [rep, obj]) expect([isTodoRow({ issues: [i] }), isBlockedRow({ issues: [i] })]).toEqual([true, false])
})

test('數量說明（quantity.reason）：兩語系鍵一致，含 object_count_not_frequency、repeat_suggested', () => {
  const reasonsOf = (res: unknown) => (res as { workbench: { drafts: { quantity: { reason: Record<string, string> } } } })
    .workbench.drafts.quantity.reason
  expect(Object.keys(reasonsOf(en)).sort()).toEqual(Object.keys(reasonsOf(zhTW)).sort())
  for (const res of [zhTW, en]) {
    for (const k of ['object_count_not_frequency', 'repeat_suggested']) expect(reasonsOf(res)[k], k).toBeTruthy()
  }
})

test('次數提醒的說明、不能採用的原因、不改的原因：兩語系的鍵一致（與後端代碼的對照由 tests/unit/test_object_count_plan.py 鎖）', () => {
  for (const k of ['countKeep', 'countBlocked', 'countAdvice'] as const)
    expect(Object.keys(en.workbench.drafts[k]).sort()).toEqual(Object.keys(zhTW.workbench.drafts[k]).sort())
  // 請人確認的文字不可以建議一個數字；鎖附的說明不提特定工具
  for (const r of [zhTW, en]) {
    const a = r.workbench.drafts.countAdvice
    for (const k of ['ask', 'ask_fix', 'ask_fix_excel', 'ask_rows', 'ask_rows_fix'] as const) expect(a[k]).not.toContain('{{n}}')
    for (const text of [a.repeat, a.ask_fix, a.ask_rows_fix, r.workbench.drafts.quantity.reason.screw_fix_repeat]) expect(text).not.toMatch(/起子|電批|driver/)
    expect(r.workbench.drafts.multiPickup).not.toMatch(/這一句做幾次|Times this sentence/)
  }
})

test('次數的顯示：去掉浮點誤差與多餘的 0', () => {
  expect([1, 2.5, 0.1 + 0.2, 4.0].map(decimal)).toEqual(['1', '2.5', '0.3', '4'])
  expect([0, 0.01, 0.004, 0.00125].map(decimal)).toEqual(['0', '0.01', '0.004', '0.0013'])  // 小於 0.01 不顯示成 0
})

test('Excel 數量未預填的說明：次數已不是 1、或鎖附那一格已重複才不顯示；AI 拆成好幾列、合計正好等於 Excel 數量也照樣顯示', () => {
  const FIX = { seq: 'CM', x4: { x_code: 'x_screw_fix' } }
  const PICK = { seq: 'GM', p5: { p_base_code: null } }
  type D = Parameters<typeof quantityNote>[0]
  const draft = (content: Record<string, unknown>, reason: string, applied = false) =>
    ({ group_key: 'g', content: { frequency: 1, object_vocab_id: 'v', ...content }, parse_snapshot: { quantity: { excel: 4, rule: '1', applied, reason } } }) as unknown as D
  const shown = (...ds: D[]) => ds.map(d => !!quantityNote(d))
  const fix = (repeat?: number, x = FIX) => draft({ cycle: { ...x, x4: { ...x.x4, repeat_count: repeat } } }, 'screw_fix_repeat')
  const pick = (reason: string, frequency = 1) => draft({ cycle: PICK, frequency }, reason)
  expect(shown(fix())).toEqual([true])
  expect(shown(fix(4))).toEqual([false])
  expect(shown(fix(3))).toEqual([false])  // 人已經設過重複
  expect(shown(fix(), fix(), fix(), fix())).toEqual([true, true, true, true])
  for (const reason of ['ai_expanded', 'object_count_not_frequency']) {
    expect(shown(...Array.from({ length: 4 }, () => pick(reason)))).toEqual([true, true, true, true])
    expect(shown(pick(reason, 4))).toEqual([false])
  }
  expect(shown(draft({ cycle: PICK, frequency: 4 }, '', true))).toEqual([true])  // 已預填的照樣說明
})

test('數量提示文案 zh-TW／en 對稱', () => {
  const keys = (o: Record<string, unknown>, ks: string[]) => ks.reduce<unknown>((a, k) => (a as Record<string, unknown>)?.[k], o)
  for (const res of [zhTW, en] as unknown as Array<Record<string, unknown>>) {
    for (const path of [
      ['workbench', 'drafts', 'repeatSuggestion'], ['workbench', 'drafts', 'repeatAdopt'], ['workbench', 'drafts', 'repeatAsFrequency'],
      ['workbench', 'drafts', 'hintSkip'], ['workbench', 'drafts', 'repeatAsFrequencyFrom'], ['workbench', 'drafts', 'objectCountAdopt'], ['workbench', 'drawer', 'conflict'],
      ['workbench', 'drafts', 'hintGone'], ['workbench', 'drafts', 'multiPickup'],
      ['workbench', 'workRows', 'issueTip', 'multi_pickup'], ['workbench', 'workRows', 'issue', 'multi_pickup'], ['workbench', 'workRows', 'filter', 'review'],
      ['workbench', 'drafts', 'quantity', 'reason', 'object_count_not_frequency'], ['workbench', 'drafts', 'quantity', 'reason', 'repeat_suggested'],
      ['workbench', 'workRows', 'issueTip', 'repeat_suggestion'], ['workbench', 'workRows', 'issueTip', 'object_count'],
      ['workbench', 'workRows', 'issue', 'repeat_suggestion'], ['workbench', 'workRows', 'issue', 'object_count'], ['workbench', 'slot', 'xRepeatAria'],
    ]) expect(typeof keys(res, path), path.join('.')).toBe('string')
  }
})
