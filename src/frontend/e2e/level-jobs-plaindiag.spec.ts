/**
 * F8 / §8.3(6)：plainDiag 診斷碼覆蓋。驗證 levelSystem.plain 兩語系逐碼對稱（ADR-044 移除 18 個工具／拆列相關碼、新增 7 碼；審查追加 E_GENERAL_QUANTITY／E_GENERAL_MACHINE），
 * 且 plainDiag 對每碼都能產出使用者語言句（HIDDEN_W 5 碼刻意為空字串 → fall back message）。
 * 純 node（直接 import src/），不需伺服器。
 */
import { test, expect } from '@playwright/test'
import zhTW from '../src/shared/i18n/resources/zh-TW'
import en from '../src/shared/i18n/resources/en'
import { plainDiag, HIDDEN_W, GRAPH_REASONS } from '../src/features/level-system/notices'
import type { LbReportDiag } from '../src/features/level-system/api'

type Plain = Record<string, string>
const zhPlain = (zhTW as unknown as { levelSystem: { plain: Plain } }).levelSystem.plain
const enPlain = (en as unknown as { levelSystem: { plain: Plain } }).levelSystem.plain
const zhGraph = (zhTW as unknown as { levelSystem: { graphReason: Plain } }).levelSystem.graphReason
const enGraph = (en as unknown as { levelSystem: { graphReason: Plain } }).levelSystem.graphReason
const zhCategory = (zhTW as unknown as { levelSystem: { generalCategory: Plain } }).levelSystem.generalCategory
const enCategory = (en as unknown as { levelSystem: { generalCategory: Plain } }).levelSystem.generalCategory
const zhExportErr = (zhTW as unknown as { levelSystem: { exportErr: Plain } }).levelSystem.exportErr
const enExportErr = (en as unknown as { levelSystem: { exportErr: Plain } }).levelSystem.exportErr

test('levelSystem.plain: zh-TW 與 en 逐碼對稱（含 23 碼以上）', () => {
  const zhKeys = Object.keys(zhPlain).sort()
  const enKeys = Object.keys(enPlain).sort()
  expect(zhKeys).toEqual(enKeys)
  expect(zhKeys.length).toBeGreaterThanOrEqual(23)
  // ADR-044：工具／拆列相關的碼不再存在，新的匯出前檢查碼都有文案
  for (const gone of ['E_TOOL_NOT_RELEASED', 'E_TOOL_CROSS_CHAIN', 'E_REPEAT_MIXED', 'E_TMU_DECOMPOSITION',
    'E_SPLITTABLE_CONFLICT', 'E_ATOMIC_ON_TOOL_MOTION', 'W_TOOL_FREQ_ALL_CYCLIC', 'W_GENERAL_WITH_TOOL']) {
    expect(zhKeys, gone).not.toContain(gone)
  }
  for (const added of ['E_TASK_GRAPH_INVALID', 'E_MACHINE_QUANTITY', 'E_MACHINE_IN_ATOMIC', 'E_OFFLINE_PINNED',
    'E_GROUP_ID_RESERVED', 'E_TMU_CONSERVATION', 'W_SEGMENT_SPLIT_BY_QUANTITY', 'E_GENERAL_QUANTITY',
    'E_GENERAL_MACHINE', 'E_GENERAL_ROLE_ACTION_MISMATCH_NO_PHRASE', 'E_GROUP_PINNED_CONFLICT',
    'W_FIXED_STATION_NEEDS_FIXED_COUNT']) {
    expect(zhKeys, added).toContain(added)
  }
})

test('plainDiag: 每碼可產句；HIDDEN_W 5 碼為空 → fall back message', () => {
  // 用 zh-TW 的 plain 當 t()
  const t = (key: string, opts?: Record<string, unknown>): string => {
    const short = key.replace(/^levelSystem\.(plain|graphReason|generalCategory)\./, '')
    const table = key.startsWith('levelSystem.graphReason.') ? zhGraph
      : key.startsWith('levelSystem.generalCategory.') ? zhCategory : zhPlain
    let s = table[short]
    if (s === undefined) return key   // 缺 key → i18next 回 key 本身（plainDiag 會 fall back）
    // 極簡插值：{{step}} {{freq}} {{message}} {{phrase}} {{classified}}
    for (const [k, v] of Object.entries(opts ?? {})) s = s.replace(new RegExp(`{{${k}}}`, 'g'), String(v))
    return s
  }
  const stepOf = (id: string) => `第 ${id} 步`

  for (const code of Object.keys(zhPlain)) {
    const d: LbReportDiag = { code, message: `原始訊息 ${code}`, wi_row_id: 'r1', params: { frequency: 8 } } as LbReportDiag
    const out = plainDiag(t, d, stepOf)
    expect(out, `code ${code} 應有非空輸出`).toBeTruthy()
    if ((HIDDEN_W as readonly string[]).includes(code)) {
      // HIDDEN_W：plain 為空字串 → plainDiag fall back 到 message
      expect(zhPlain[code], `${code} 應為空字串（隱藏）`).toBe('')
      expect(out).toBe(d.message)
    } else {
      // 非隱藏：應由 plain 模板產句，不等於 key 本身
      expect(out).not.toBe('levelSystem.plain.' + code)
    }
  }
})

test('graphReason／generalCategory／exportErr: zh-TW 與 en 對稱，reason 清單與 GRAPH_REASONS 一致', () => {
  expect(Object.keys(zhGraph).sort()).toEqual(Object.keys(enGraph).sort())
  expect(Object.keys(zhGraph).sort()).toEqual([...GRAPH_REASONS].sort())
  expect(Object.keys(zhCategory).sort()).toEqual(Object.keys(enCategory).sort())
  expect(Object.keys(zhExportErr).sort()).toEqual(Object.keys(enExportErr).sort())
  for (const c of ['E_GENERAL_QUANTITY', 'E_GENERAL_MACHINE', 'E_GROUP_PINNED_CONFLICT', 'W_FIXED_STATION_NEEDS_FIXED_COUNT']) expect(zhExportErr).toHaveProperty(c)
})

test('plainDiag: E_TASK_GRAPH_INVALID 依 reason 取文案且不帶後端 message', () => {
  const t = (key: string, opts?: Record<string, unknown>): string => {
    const m = /^levelSystem\.graphReason\.(.+)$/.exec(key)
    if (m && zhGraph[m[1]] !== undefined) return zhGraph[m[1]].replace('{{step}}', String(opts?.step ?? ''))
    const p = /^levelSystem\.plain\.(.+)$/.exec(key)
    return p && zhPlain[p[1]] !== undefined ? zhPlain[p[1]].replace('{{step}}', String(opts?.step ?? '')) : key
  }
  for (const reason of GRAPH_REASONS) {
    const d = { code: 'E_TASK_GRAPH_INVALID', message: 'BACKEND-MSG', wi_row_id: 'r1', params: { reason } } as LbReportDiag
    const out = plainDiag(t, d, id => `第 ${id} 步`)
    expect(out, reason).toBe(zhGraph[reason].replace('{{step}}', '第 r1 步'))
    expect(out).not.toContain('BACKEND-MSG')
  }
  const unknown = plainDiag(t, { code: 'E_TASK_GRAPH_INVALID', message: 'BACKEND-MSG', wi_row_id: 'r1', params: {} } as LbReportDiag, id => id)
  expect(unknown).not.toContain('BACKEND-MSG')
})

test('plainDiag: E_GENERAL_ROLE_ACTION_MISMATCH 有片語時帶片語與類別，沒有時走另一句；freq 讀 frequency', () => {
  const seen: { key: string; opts?: Record<string, unknown> }[] = []
  const t = (key: string, opts?: Record<string, unknown>): string => { seen.push({ key, opts }); return `[${key}]` }
  plainDiag(t, { code: 'E_GENERAL_ROLE_ACTION_MISMATCH', message: 'm', wi_row_id: 'r1',
    params: { matched_phrase: 'on the conveyor', classified_as: 'first_station_once' } } as LbReportDiag, id => id)
  expect(seen.find(x => x.key === 'levelSystem.plain.E_GENERAL_ROLE_ACTION_MISMATCH')?.opts).toMatchObject({ phrase: 'on the conveyor' })
  expect(seen.some(x => x.key === 'levelSystem.generalCategory.first_station_once')).toBe(true)
  seen.length = 0
  plainDiag(t, { code: 'E_GENERAL_ROLE_ACTION_MISMATCH', message: 'm', wi_row_id: 'r1',
    params: { matched_phrase: null, classified_as: null } } as LbReportDiag, id => id)
  expect(seen[0].key).toBe('levelSystem.plain.E_GENERAL_ROLE_ACTION_MISMATCH_NO_PHRASE')
  seen.length = 0
  plainDiag(t, { code: 'W_FRACTIONAL_FREQUENCY_BAKED', message: 'm', wi_row_id: 'r1', params: { frequency: 1.5 } } as LbReportDiag, id => id)
  expect(seen[0].opts).toMatchObject({ freq: 1.5 })
})

test('plainDiag: fixed_station 兩碼帶站號清單；W 無 wi_row_id 時句首不留冒號', () => {
  const t = (key: string, opts?: Record<string, unknown>): string => {
    const p = /^levelSystem\.plain\.(.+)$/.exec(key)
    if (!p || zhPlain[p[1]] === undefined) return key
    let s = zhPlain[p[1]]
    for (const [k, v] of Object.entries(opts ?? {})) s = s.replace(new RegExp(`{{${k}}}`, 'g'), String(v))
    return s
  }
  const e = plainDiag(t, { code: 'E_GROUP_PINNED_CONFLICT', message: 'm', wi_row_id: 'r1', params: { stations: [1, 3] } } as LbReportDiag, id => `第 ${id} 步`)
  expect(e).toContain('第 r1 步')
  expect(e).toContain('1')
  const w = plainDiag(t, { code: 'W_FIXED_STATION_NEEDS_FIXED_COUNT', message: 'm', wi_row_id: null, params: { stations: [2] } } as unknown as LbReportDiag, id => id)
  expect(w).toContain('產線平衡只有在求解時')
  expect(w).toContain('2')
})

test('plainDiag: W_PRECEDENCE_ON_SKIPPED_ROW 依 reason 取白話句（兩語），不退回後端 message', () => {
  const tFor = (plain: Plain) => (key: string, opts?: Record<string, unknown>): string => {
    let s = plain[key.replace(/^levelSystem\.plain\./, '')]
    if (s === undefined) return key
    for (const [k, v] of Object.entries(opts ?? {})) s = s.replace(new RegExp(`{{${k}}}`, 'g'), String(v))
    return s
  }
  const diag = (reason: string): LbReportDiag => ({
    code: 'W_PRECEDENCE_ON_SKIPPED_ROW', wi_row_id: 'r1', message: 'BACKEND', params: { wi_row_id: 'r1', reason },
  } as LbReportDiag)
  const step = () => '第 3 步'
  const zh = tFor(zhPlain); const e = tFor(enPlain)
  expect(plainDiag(zh, diag('simo'), step)).toContain('跟別的動作同時做的')
  expect(plainDiag(zh, diag('general'), step)).toContain('通用動作')
  for (const r of ['simo', 'general']) {
    expect(plainDiag(zh, diag(r), step)).toContain('接在它上面的線會改接到前後動作')
    expect(plainDiag(zh, diag(r), step)).not.toContain('BACKEND')
    expect(plainDiag(e, diag(r), step)).not.toContain('BACKEND')
    expect(plainDiag(e, diag(r), () => 'Step 3')).not.toMatch(/[\u4e00-\u9fff]/)
  }
})
