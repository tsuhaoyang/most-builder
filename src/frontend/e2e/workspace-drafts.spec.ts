/**
 * ADR-038 W4：工作區畫面（編輯區、三種輸入、寫入工時表）。
 *
 * 全部 /api/** 由 page.route 攔截，編輯區由一個記憶體內的假後端（FakeDrafts）模擬狀態機：
 * 新增→pending、「確認全部」→（確認並）committed。非 GET 的未預期端點一律 500（不讓前端靜默打錯端點）。
 *
 * 涵蓋（delivery plan〈W4〉第 6、7 項）：
 * - 手動新增 → 進編輯區（不是直接進工時表）→ 確認 → 寫入（帶 base_revision）
 * - 單句 → 一組草稿 → 確認全部（確認並寫入）；AI 降級訊息
 * - 確認全部時 409（版本衝突）→ 提示並保留草稿；409 ROWS_BLOCKED 顯示對應文案
 * - 過期與不完整的標示；編輯草稿 → PATCH；表上有未存檔修改時擋寫入
 * - 畫面上不再有「採用到編輯器」
 */
import { test, expect, type Page, type Route } from '@playwright/test'
import zhTW from '../src/shared/i18n/resources/zh-TW'
import errorsZh from '../src/shared/i18n/resources/errors.zh-TW'
import { openSection } from './sections'

test.setTimeout(60_000)

const WS = 'ws-w4'
const ADMIN_ME = { employee_no: 'IEC141289', roles: ['admin'], level: 3 }
const MOCK_CASES = {
  total: 1,
  items: [{
    process_version_id: 'pv-w4', worksheet_id: WS, version_no: 'v1', status: 'draft',
    site_id: 'st-1', site_name: 'Site A', product_id: 'p1', product_name: 'Product X',
    sku_id: 'sk1', sku_name: 'SKU 001', process_name: '工作區測試', total_tmu: 0,
    created_at: '2026-01-01T00:00:00Z', approved_at: null, model_label: null, version_count: 1,
    versions: [{ process_version_id: 'pv-w4', worksheet_id: WS, version_no: 'v1',
      status: 'draft', total_tmu: 0, created_at: '2026-01-01T00:00:00Z', approved_at: null }],
  }],
}
const MOCK_OPTS = {
  code: 'MINIMOST_FACTORY_V2', multiplier: 1,
  a_bands: { reach: [{ max_value: 5, index: 2 }], twist: [{ max_value: null, index: 0 }], foot: [{ max_value: null, index: 0 }] },
  b: [], g: [{ code: 'g_simple', label: '簡單抓握', modifier_key: null, requires_modifier: false },
    { code: 'g_pick_collect', label: '拿取(收集)', modifier_key: null, requires_modifier: false }],
  p_bases: [{ code: 'p_put', label: '放置', label_en: 'Put' }], p_addons: [],
  m_verbs: [{ code: 'm_push', label: '推', pricing_kind: 'distance_ladder' }, { code: 'm_slide', label: '滑', pricing_kind: 'distance_ladder' }],
  x: [{ code: 'x_none', label: '無機器時間', mode: 'none' }],
  i: [{ code: 'i_none', label: '無', label_en: 'None' }],
}
const IMPORT = 'imp-w5'
const GM = { seq: 'GM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 5 }, g2: { g_code: 'g_simple' } }

interface Draft {
  id: string; worksheet_id: string; group_key: string; order_in_group: number; sort_order: number
  source: string; status: string; content: Record<string, unknown>
  ai_candidates: null; ai_parse_run_id: null; import_row_id: null; source_revision: number
  created_by: string; created_at: string; updated_by: string | null; updated_at: string
  confirmed_by: string | null; confirmed_at: string | null; committed_by: string | null
  committed_at: string | null; committed_wi_row_id: string | null
  source_rule_set_id: null; parse_snapshot: Record<string, unknown> | null; stale_reason: string | null
  /** 原話與上傳檔列號（後端讀取時帶出；v2_0064） */
  source_text?: string | null; source_row_no?: number | null
}

/** 後端契約 ObjectCountPlanOut：按「採用」會改哪些列（changed），同一句哪些列不改（kept） */
interface CountPlan { n: number; changed: string[]; kept: Array<{ row_id: string; reason: string }> }
/** object_count 提示的 detail */
const countNote = (over: Record<string, unknown> = {}) =>
  ({ n: null, advice: 'ask', reason: null, screw_fix: false, frequency: 1, repeat: 1, evidence: ['一次拿 4 個'], ...over })

/** 後端 `no_distance.zero_distances` 的模擬 */
function zeroed(c: Record<string, Record<string, unknown>>) {
  const out = { ...c }
  for (const k of ['a0', 'a3', 'a6']) if (out[k]) out[k] = { ...out[k], reach_cm: 0, foot_cm: 0 }
  if (out.m3) out.m3 = { ...out.m3, m_components: (out.m3.m_components as object[]).map(x => ({ ...x, distance_cm: 0 })) }
  return out
}

class FakeDrafts {
  cases = MOCK_CASES
  drafts: Draft[] = []
  revision = 1
  rows: Array<Record<string, unknown>> = []
  /** 存檔時由內容重算工時（同後端）；沒設就維持原值 */
  tmuOf: ((cycle: unknown) => number) | null = null
  commits: Array<Record<string, unknown>> = []
  saves: Array<Record<string, unknown>> = []
  patches: Array<Record<string, unknown>> = []
  uploadQuery: string | null = null
  // 欄位自動辨識測試用：上傳回傳的表格與匯入設定檔；mapBody＝最後一次送出的欄位對應
  uploadGrid: unknown[][] = [['描述'], ['拿起螺絲'], ['長'.repeat(30)]]
  uploadFields = ['description']
  uploadProfiles: unknown[] = []
  mapBody: Record<string, unknown> | null = null
  jobBody: Record<string, unknown> | null = null
  jobPolls = 0
  blankRequests: string[][] = []
  sentence: { status: 'ai_service' | 'degraded' | 'rule_based'; reason?: { error_kind: string } } = { status: 'rule_based' }
  commitFails: Array<{ status: number; code: string }> = []
  private n = 0

  add(content: Record<string, unknown>, extra: Partial<Draft> = {}): Draft {
    this.n += 1
    const now = new Date().toISOString()
    const d: Draft = {
      id: `d${this.n}`, worksheet_id: WS, group_key: extra.group_key ?? `g${this.n}`, order_in_group: 0,
      sort_order: this.n, source: 'manual', status: 'pending', content, ai_candidates: null,
      ai_parse_run_id: null, import_row_id: null, source_revision: this.revision, created_by: 'IEC141289',
      created_at: now, updated_by: null, updated_at: now, confirmed_by: null, confirmed_at: null,
      committed_by: null, committed_at: null, committed_wi_row_id: null, source_rule_set_id: null,
      parse_snapshot: null, stale_reason: null, ...extra,
    }
    this.drafts.push(d)
    return d
  }

  worksheet() {
    return { worksheet_id: WS, status: 'draft', total_tmu: 0, rows: this.rows, default_rule_set: null,
      revision_no: this.revision, content_hash: null, distance_check_required: false }
  }

  /** 後端讀取時算的檢查（ADR-041 §3.4）的模擬：解析不完整、AI 不認得的代碼、測試指定的問題。 */
  issuesOf(d: Draft): Array<{ code: string; severity: string; field: string | null; detail: Record<string, unknown> }> {
    const out = [...(this.extraIssues[d.id] ?? [])]
    if (d.parse_snapshot?.complete === false) out.unshift({ code: 'parse_incomplete', severity: 'block', field: 'cycle', detail: {} })
    if (((d.parse_snapshot?.issues as string[] | undefined) ?? []).includes('ai_unknown_code') && !this.reviewed.has(d.id))
      out.push({ code: 'ai_unknown_code', severity: 'block', field: 'cycle', detail: {} })
    // ADR-049 D6：AI 拆解的提示（hint，不擋確認）
    const snapIssues = (d.parse_snapshot?.issues as string[] | undefined) ?? []
    const mism = snapIssues.filter(i => i.startsWith('ai_semantic_mismatch:')).map(i => i.split(':')[1])
    if (mism.length) out.push({ code: 'ai_semantic_mismatch', severity: 'hint', field: 'cycle', detail: { codes: mism } })
    if (snapIssues.includes('ai_possible_duplicate'))
      out.push({ code: 'ai_possible_duplicate', severity: 'hint', field: 'cycle', detail: {} })
    // ADR-049 A3／A4：數量提示（hint）；次數被動過或略過後不再顯示，與後端同一個規則（改別的欄位不算）
    const snap = d.parse_snapshot as { repeat_suggestion?: { n: number; slot: string; evidence: string }; object_count?: { n: number; evidence: string }; dismissed?: string[] } | null
    if (snap) {
      if (snap.repeat_suggestion && !this.touched.has(d.id) && !this.repeatTouched.has(d.id) && !snap.dismissed?.includes('repeat_suggestion'))
        out.push({ code: 'repeat_suggestion', severity: 'hint', field: 'cycle', detail: { ...snap.repeat_suggestion } })
      if (snap.object_count && !this.touched.has(d.id) && !snap.dismissed?.includes('object_count'))
        out.push({ code: 'object_count', severity: 'hint', field: null,
          detail: countNote({ n: snap.object_count.n, advice: 'adopt', frequency: d.content.frequency ?? 1, evidence: [snap.object_count.evidence] }) })
    }
    // ADR-049 2026-12-31：選了「拿取(收集)」——看目前內容，手動列、人改過的列都提示（與後端同一個規則）
    const g2 = (d.content.cycle as { g2?: { g_code?: string } } | undefined)?.g2
    if (g2?.g_code === 'g_pick_collect' && !snap?.dismissed?.includes('multi_pickup'))
      out.push({ code: 'multi_pickup', severity: 'hint', field: 'cycle', detail: {} })
    return out
  }

  /** 次數（frequency）、鎖附那一格的重複（x4）被人動過的列 */
  touched = new Set<string>()
  repeatTouched = new Set<string>()
  /** 存檔時不管有沒有改距離輸入，都把沒帶狀態的列退回未標示（模擬後端判定距離過期） */
  resetAllDistances = false
  /** 每一列的處理紀錄；沒指定＝固定兩筆 */
  events: Record<string, Array<Record<string, unknown>>> = {}
  /** 後端算好的「採用會改哪些列」；沒指定＝只有原列（判斷規則由後端測試鎖，這裡只給結果） */
  countPlans: Record<string, CountPlan> = {}
  adoptCalls: Array<{ id: string; expected: string[] }> = []
  countPlanOf(d: Draft): CountPlan {
    return this.countPlans[d.id] ?? { n: (d.parse_snapshot as { object_count: { n: number } }).object_count.n, changed: [d.id], kept: [] }
  }
  dismissCalls: Array<{ id: string; code: string }> = []

  workRows() {
    const open = this.drafts.filter(d => d.status === 'pending' || d.status === 'confirmed')
    const items = [
      ...this.rows.map((r, i) => ({ id: r.wi_row_id, kind: 'row', status: 'written', position: i + 1, hand: r.hand,
        wi_group: r.wi_group, narrative: (r.cycle as { narrative?: string }).narrative ?? null, narrative_en: null,
        total_tmu: 10, frequency: 1, distance_status: r.distance_status, source: null, stages: {}, stale_reason: null, issues: [],
        source_text: r.source_text ?? null, source_group_key: r.source_group_key ?? null, source_row_no: r.source_row_no ?? null })),
      ...open.map((d, i) => ({ id: d.id, kind: 'draft', status: d.status, position: this.rows.length + i + 1,
        hand: null, wi_group: d.content.wi_group ?? null, narrative: d.content.narrative ?? null, narrative_en: null,
        total_tmu: null, frequency: 1, distance_status: d.content.distance_status ?? null, source: d.source,
        stages: this.stages[d.id] ?? { input: { outcome: 'done', actor: 'IEC141289', occurred_at: '2026-12-16T01:00:00Z' } },
        stale_reason: d.stale_reason, issues: this.issuesOf(d),
        source_text: d.source_text ?? null, source_group_key: d.source_text ? d.group_key : null,
        source_row_no: d.source_row_no ?? null,
        object_count_plan: this.issuesOf(d).some(i => i.code === 'object_count' && i.detail.advice === 'adopt') ? this.countPlanOf(d) : null })),
    ]
    const blocked = open.filter(d => this.issuesOf(d).some(i => i.severity === 'block')).length
    // 只有 AI 審核提示（hint）、沒有擋下問題的草稿（與後端 summary.review_rows 同一個定義）
    const review = open.filter(d => { const is = this.issuesOf(d); return !is.some(i => i.severity === 'block')
      && is.some(i => ['ai_semantic_mismatch', 'ai_possible_duplicate', 'repeat_suggestion', 'object_count', 'multi_pickup', 'name_fragment', 'hand_unclear', 'hand_differs'].includes(i.code)) }).length
    return { worksheet_id: WS, revision_no: this.revision, layout_version_id: null, items,
      summary: { total: items.length, written: this.rows.length, unconfirmed: open.length,
        pending: open.filter(d => d.status === 'pending').length, blocked_rows: blocked, review_rows: review, by_code: {} } }
  }

  reviewed = new Set<string>()
  reviewedCalls: string[] = []
  extraIssues: Record<string, Array<{ code: string; severity: string; field: string | null; detail: Record<string, unknown> }>> = {}
  stages: Record<string, Record<string, { outcome: string; actor: string; occurred_at: string }>> = {}
}

function install(page: Page, fake: FakeDrafts) {
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
  const err = (route: Route, status: number, code: string, detail: Record<string, unknown> = {}) =>
    json(route, { error: { code, message: code, detail: { code, ...detail } } }, status)

  return page.route('/api/**', async route => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    const method = req.method()
    const body = () => JSON.parse(req.postData() ?? '{}')

    if (path === `/api/v2/worksheets/${WS}/drafts` && method === 'GET')
      return json(route, { worksheet_id: WS, items: fake.drafts })
    if (path === `/api/v2/worksheets/${WS}/drafts` && method === 'POST') {
      const items = (body().items as Array<{ content: Record<string, unknown> }>).map(i => fake.add(i.content))
      return json(route, { worksheet_id: WS, items }, 201)
    }
    if (path === `/api/v2/worksheets/${WS}/work-rows` && method === 'GET') return json(route, fake.workRows())
    if (path === `/api/v2/worksheets/${WS}/work-rows/confirm` && method === 'POST') {
      // 一次確認（ADR-041 §1）：有擋下 → 409 ROWS_BLOCKED；否則確認全部再寫入
      const b = body()
      fake.commits.push(b)
      const fail = fake.commitFails.shift()
      if (fail) return err(route, fail.status, fail.code, { current_revision: String(fake.revision + 1) })
      if (b.base_revision !== fake.revision) return err(route, 409, 'WORKSHEET_REVISION_CONFLICT')
      const open = fake.drafts.filter(d => d.status === 'pending' || d.status === 'confirmed')
      const blocked = open.map(d => ({ row_id: d.id, codes: fake.issuesOf(d).filter(i => i.severity === 'block').map(i => i.code) }))
        .filter(x => x.codes.length)
      if (blocked.length) return err(route, 409, 'ROWS_BLOCKED', { blocked_count: blocked.length, rows: blocked })
      for (const d of open) { d.status = 'confirmed'; d.confirmed_by = 'IEC141289'; d.confirmed_at = 'x' }
      const done = fake.drafts.filter(d => d.status === 'confirmed')
      for (const d of done) {
        d.status = 'committed'; d.committed_by = 'IEC141289'; d.committed_at = 'x'; d.committed_wi_row_id = `r-${d.id}`
        fake.rows.push({ wi_row_id: `r-${d.id}`, seq_no: fake.rows.length + 1, hand: 'RH', sub_activity: null,
          key_parts: null, object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null,
          frequency: 1, simo_group_id: null, wi_group: (d.content.wi_group as string) ?? null, distance_status: null,
          source_module_id: null, source_module_version: null,
          cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: `已寫入 ${d.id}`, narrative_en: null,
            slot_inputs: d.content.cycle, rule_set_id: 'rs-1', breakdown: [] },
          level: null, lb_tags: null })
      }
      fake.revision += 1
      return json(route, { worksheet_id: WS, revision_no: fake.revision, committed: done })
    }
    const patch = path.match(/^\/api\/v2\/worksheet-drafts\/([^/]+)$/)
    if (patch && method === 'PATCH') {
      const d = fake.drafts.find(x => x.id === patch[1])!
      fake.patches.push(body())
      const x4 = (c: Record<string, unknown>) => JSON.stringify((c.cycle as { x4?: { repeat_count?: number } } | undefined)?.x4?.repeat_count ?? 1)
      if ((d.content.frequency ?? 1) !== (body().content.frequency ?? 1)) fake.touched.add(d.id)
      if (x4(d.content) !== x4(body().content)) fake.repeatTouched.add(d.id)
      d.content = body().content
      if (d.content.distance_status === 'not_applicable') {  // 後端：無距離＝距離 0，並記下清掉的值
        const c = d.content.cycle as Record<string, { reach_cm?: number; m_components?: Array<{ distance_cm: number }> }>
        const was = { ...(c.a0?.reach_cm ? { a0: [c.a0.reach_cm, 0] } : {}), ...(c.m3?.m_components ? { m3: c.m3.m_components.map(m => m.distance_cm) } : {}) }
        d.content = { ...d.content, cycle: zeroed(d.content.cycle as never) }
        d.parse_snapshot = { ...(d.parse_snapshot as object), no_distance: { was } } as never
      }
      d.status = 'pending'; d.confirmed_by = null; d.confirmed_at = null
      return json(route, d)
    }
    if (patch && method === 'DELETE') {
      fake.drafts = fake.drafts.filter(x => x.id !== patch[1])
      return route.fulfill({ status: 204 })
    }
    if (path === `/api/v2/worksheets/${WS}/drafts/from-sentence` && method === 'POST') {
      const b = body()
      const key = `s${fake.drafts.length + 1}`
      const source = fake.sentence.status === 'ai_service' ? 'ai_service' : 'rule_based'
      const snap = (complete: boolean) => ({ complete, issues: complete ? [] : ['missing_core_g'], cycle_hash: 'h',
        ai_status: fake.sentence.status, action_id: 'a', routing_status: 'review', wi_group_truncated: false })
      const items = [
        fake.add({ cycle: GM, wi_group: b.text, hand: b.hand, narrative: '拿起螺絲' }, { group_key: key, order_in_group: 0, source, parse_snapshot: snap(true) }),
        fake.add({ cycle: GM, wi_group: b.text, hand: b.hand, narrative: '放到治具' }, { group_key: key, order_in_group: 1, source, parse_snapshot: snap(true) }),
      ]
      return json(route, { worksheet_id: WS, group_key: key, items,
        ai: { run_id: null, status: fake.sentence.status, reason: fake.sentence.reason ?? null,
          routing_status: 'review', routing_reasons: [] } }, 201)
    }
    if (path === '/api/v2/imports/upload' && method === 'POST') {
      fake.uploadQuery = url.search.replace(/^\?/, '')
      return json(route, { import_id: IMPORT, source_name: 'w5.xlsx', target_fields: fake.uploadFields,
        required_fields: ['description'], suggested_sheet: 'S1', suggested_header_row: 0, profiles: fake.uploadProfiles,
        sheets: [{ name: 'S1', n_rows: fake.uploadGrid.length, n_cols: fake.uploadGrid[0].length, grid: fake.uploadGrid }] })
    }
    if (path === `/api/v2/imports/${IMPORT}/map` && method === 'POST') {
      fake.mapBody = body()
      return json(route, { import_id: IMPORT, fields: ['description'], n: 2, warnings: [],
        rows: [{ description: '拿起螺絲' }, { description: '長'.repeat(30) }] })
    }
    if (path === `/api/v2/imports/${IMPORT}/parse-jobs` && method === 'POST') {
      fake.jobBody = body()
      return json(route, { id: 'job-w5', import_id: IMPORT, status: 'queued', total: 2, processed: 0,
        succeeded: 0, review: 0, failed: 0 }, 201)
    }
    if (path === `/api/v2/imports/${IMPORT}/parse-jobs/job-w5` && method === 'GET') {
      fake.jobPolls += 1
      if (fake.jobPolls === 2) fake.add({ cycle: GM, narrative: '拿起螺絲' }, { source: 'rule_based', import_row_id: 'ir1' } as never)
      const done = fake.jobPolls >= 2
      return json(route, { id: 'job-w5', import_id: IMPORT, status: done ? 'completed' : 'running', total: 2,
        processed: done ? 2 : 0, succeeded: 0, review: done ? 2 : 0, failed: 0 })
    }
    if (path === `/api/v2/worksheets/${WS}/drafts/blank-from-import` && method === 'POST') {
      const ids = body().import_row_ids as string[]
      fake.blankRequests.push(ids)
      const made = ids.filter(id => !fake.drafts.some(d => d.import_row_id === id)).map(id =>
        fake.add({ cycle: { seq: 'GM' }, narrative: '長'.repeat(30) }, { source: 'imported', import_row_id: id,
          parse_snapshot: { complete: false, issues: ['blank_from_import'] } } as never))
      return json(route, { worksheet_id: WS, items: made }, 201)
    }
    if (path === `/api/v2/imports/${IMPORT}/parse-jobs/job-w5/items`) {
      const done = fake.jobPolls >= 2
      const has = (id: string) => fake.drafts.some(d => d.import_row_id === id)
      return json(route, { job_id: 'job-w5', items: done ? [
        { item_id: 'i1', import_row_id: 'ir1', source_row_no: 1, description: '拿起螺絲', status: 'review', has_drafts: has('ir1'), reason: null, ai_error_kind: null },
        { item_id: 'i2', import_row_id: 'ir2', source_row_no: 2, description: '長'.repeat(30), status: 'review', has_drafts: has('ir2'), reason: 'text_too_long', ai_error_kind: null },
      ] : [] })
    }
    if (path === '/api/v2/wi-ai/status') return json(route, { enabled: false, available: false })
    const review = path.match(/^\/api\/v2\/worksheets\/[^/]+\/rows\/([^/]+)\/review$/)
    if (review && method === 'POST') {
      const d = fake.drafts.find(x => x.id === review[1])
      if (!d) return err(route, 404, 'NOT_FOUND')
      fake.reviewedCalls.push(review[1])
      fake.reviewed.add(d.id)
      return json(route, { row_id: d.id, recorded: true })
    }
    const adopt = path.match(/^\/api\/v2\/worksheets\/[^/]+\/rows\/([^/]+)\/adopt-object-count$/)
    if (adopt && method === 'POST') {
      const d = fake.drafts.find(x => x.id === adopt[1])
      if (!d) return err(route, 404, 'NOT_FOUND')
      fake.adoptCalls.push({ id: d.id, expected: body().expected_row_ids as string[] })
      const plan = fake.countPlanOf(d)
      for (const id of plan.changed) {
        const t = fake.drafts.find(x => x.id === id)!
        t.content = { ...t.content, frequency: plan.n }
        fake.touched.add(t.id)
      }
      return json(route, plan)
    }
    const dismiss = path.match(/^\/api\/v2\/worksheets\/[^/]+\/rows\/([^/]+)\/dismiss-hint$/)
    if (dismiss && method === 'POST') {
      const d = fake.drafts.find(x => x.id === dismiss[1])
      if (!d) return err(route, 404, 'NOT_FOUND')
      const code = body().code as string
      fake.dismissCalls.push({ id: d.id, code })
      const snap = (d.parse_snapshot ?? {}) as { dismissed?: string[] }
      d.parse_snapshot = { ...snap, dismissed: [...(snap.dismissed ?? []), code] } as never
      return json(route, { row_id: d.id, recorded: true })
    }
    const events = path.match(/^\/api\/v2\/worksheets\/[^/]+\/rows\/([^/]+)\/events$/)
    if (events) return json(route, { row_id: events[1], items: fake.events[events[1]] ?? [
      { stage: 'human_edit', outcome: 'done', actor: 'IEC141289', occurred_at: '2026-12-15T10:00:00Z', detail: {},
        changes: { wi_group: ['a', 'b'] } },
      { stage: 'input', outcome: 'done', actor: 'IEC141289', occurred_at: '2026-12-15T09:00:00Z', detail: {}, changes: null },
    ] })
    if (path === `/api/v2/worksheets/${WS}` && method === 'PUT') {
      // 整份存檔（模擬後端）：有帶 distance_status 就照存；沒帶就保留，但改了距離輸入（A／M 距離、從哪裡、到哪裡）的 confirmed 退回 null
      fake.saves.push(body())
      fake.revision += 1
      const sent = new Map((body().rows as Array<Record<string, unknown>>).map(r => [r.id, r]))
      const inputs = (r: Record<string, unknown>, cycle: unknown) => {
        const c = (cycle ?? {}) as Record<string, { reach_cm?: number; m_components?: Array<{ distance_cm?: number }> } | null>
        return JSON.stringify([r.from_vocab_id ?? null, r.to_vocab_id ?? null, ...['a0', 'a3', 'a6'].map(k => c[k]?.reach_cm ?? 0),
          (c.m3?.m_components ?? []).map(m => m.distance_cm ?? 0)])
      }
      fake.rows = fake.rows.map(r => {
        const s = sent.get(r.wi_row_id)
        if (!s) return r
        const cyc = r.cycle as { slot_inputs: unknown }
        const moved = fake.resetAllDistances || inputs(r, cyc.slot_inputs) !== inputs(s, s.cycle)
        return { ...r, ...Object.fromEntries(['hand', 'wi_group', 'frequency', 'simo_group_id', 'from_vocab_id', 'to_vocab_id'].map(k => [k, s[k]])),
          distance_status: 'distance_status' in s ? s.distance_status : moved && r.distance_status === 'confirmed' ? null : r.distance_status,
          cleared_distance: s.cleared_distance ?? null,
          cycle: { ...cyc, slot_inputs: s.cycle, ...(fake.tmuOf ? { total_tmu: fake.tmuOf(s.cycle) } : {}) } }
      })
      return json(route, { ...fake.worksheet(), total_tmu: 10 })
    }
    if (path === `/api/v2/worksheets/${WS}`) return json(route, fake.worksheet())
    if (path === '/api/v2/minimost/calculate')
      return json(route, { seq: 'GM', total_tmu: 10, total_seconds: 0.36, tech_line: 'A1 B0 G1' })
    if (path === '/api/v2/me') return json(route, ADMIN_ME)
    if (path === '/api/v2/rule-sets/active') return json(route, { id: 'rs-1', code: 'MINIMOST_FACTORY_V2', name_zh: 'v2' })
    if (path.startsWith('/api/v2/rule-sets/') && path.endsWith('/options')) return json(route, MOCK_OPTS)
    if (path === '/api/v2/cases') return json(route, fake.cases)
    if (path === '/api/v2/audit-log') return json(route, { total: 0, items: [] })
    if (method === 'GET') return json(route, [])
    return json(route, { detail: `unexpected ${method} ${path}` }, 500)
  })
}

async function enterWorkspace(page: Page) {
  await page.goto('/')
  await page.waitForLoadState('networkidle')
  await page.locator('nav').first().getByRole('button', { name: /工時表/ }).click()
  await page.getByText('工作區測試').click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  // ADR-041：步驟 4「草稿與工時表」是表；輸入在步驟 2
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('draft-area')).toBeVisible()
}

async function toInput(page: Page) {
  await page.getByTestId('ws-step-2').click()
  await expect(page.getByTestId('step-input-panel')).toBeVisible()
}

async function toDrafts(page: Page) {
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('draft-area')).toBeVisible()
}

async function waitAddable(page: Page) {
  // 編輯器的試算由後端（mock）回 10 TMU 後，加入按鈕才可用
  await expect(page.getByTestId('editor-add')).toBeEnabled()
}

test('手動新增進編輯區（不直接進工時表）→ 確認 → 寫入工時表（帶 base_revision）', async ({ page }) => {
  const fake = new FakeDrafts()
  await install(page, fake)
  await enterWorkspace(page)
  await expect(page.getByText('採用到編輯器')).toHaveCount(0)

  await toInput(page)
  await page.getByTestId('editor-wi-group').fill('上料')
  await waitAddable(page)
  await page.getByTestId('editor-add').click()
  await expect(page.getByTestId('editor-msg')).toContainText('已加入編輯區')
  await toDrafts(page)
  const row = page.getByTestId('draft-row')
  await expect(row).toHaveCount(1)
  await expect(row).toHaveAttribute('data-status', 'pending')
  expect(fake.drafts[0].content.wi_group).toBe('上料')
  expect(fake.drafts[0].content.cycle).toBeTruthy()
  expect(fake.rows).toHaveLength(0)

  // ADR-041：只確認一次——確認全部未確認的列＝確認＋寫入
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 1 列')
  expect(fake.commits).toEqual([{ base_revision: 1 }])
  await expect(page.getByTestId('draft-row')).toHaveCount(0)
  await expect(page.getByTestId('work-row')).toHaveCount(1)  // 同一張表：已寫入的列在上面
  await openSection(page, 'table')
  await expect(page.getByRole('cell', { name: '已寫入 d1' })).toBeVisible()  // 重新讀回工時表（同一步驟的表）
})

test('單句 → 一組草稿 → 確認全部（確認並寫入）；AI 降級時提示', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.sentence.status = 'degraded'
  fake.sentence.reason = { error_kind: 'no_motion' }
  await install(page, fake)
  await enterWorkspace(page)
  await toInput(page)
  await page.getByTestId('input-mode-sentence').click()
  await expect(page.getByTestId('ai-status')).toContainText('AI 拆解未開啟')
  await page.getByTestId('sentence-text').fill('左手拿起螺絲放到治具')
  await page.getByTestId('sentence-submit').click()
  await expect(page.getByTestId('sentence-result')).toContainText('AI 判定這句沒有可建模的動作，已改用規則拆解')
  await toDrafts(page)
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  await expect(page.getByTestId('draft-row').first()).toHaveAttribute('data-source', 'rule_based')
  await expect(page.getByTestId('draft-counts')).toContainText('未確認 2')

  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 2 列')
})

test('寫入遇到版本衝突：提示重新載入，草稿維持已確認，再按一次可寫入', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '甲' }, { status: 'confirmed', confirmed_by: 'x', confirmed_at: 'x' })
  fake.commitFails.push({ status: 409, code: 'WORKSHEET_REVISION_CONFLICT' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已被其他人更新')
  await expect(page.getByTestId('draft-row')).toHaveAttribute('data-status', 'confirmed')
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 1 列')
})

test('不完整與過期的標示；一次確認被擋 → 篩出那一列；編輯後 PATCH 回到待確認', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: { seq: 'GM' }, narrative: '缺格位' }, {
    source: 'ai_service', parse_snapshot: { complete: false, issues: ['missing_core_g'], wi_group_truncated: true },
  })
  fake.add({ cycle: GM, narrative: '過期' }, { stale_reason: 'import_row_changed', source: 'imported' })
  await install(page, fake)
  await enterWorkspace(page)
  const [incomplete, stale] = [page.getByTestId('draft-row').nth(0), page.getByTestId('draft-row').nth(1)]
  await expect(incomplete.getByTestId('draft-incomplete')).toBeVisible()
  // 內部代碼不直接給人看：不認得的備註一律「其他備註」
  await expect(incomplete.getByTestId('draft-issues')).toContainText('其他備註')
  await expect(incomplete.getByTestId('draft-issues')).not.toContainText('missing_core_g')
  await expect(incomplete).toContainText('已截斷')
  await expect(stale.getByTestId('draft-stale')).toContainText('刪除這列後重新拆解')

  await expect(incomplete.getByTestId('work-issue-parse_incomplete')).toBeVisible()
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('1 列還有問題要處理')
  await expect(page.getByTestId('blocked-group-parse_incomplete')).toContainText('1 列：AI 沒把句子拆完整')
  await expect(page.getByTestId('work-filter-blocked')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('draft-row')).toHaveCount(1)  // 只剩被擋下的那一列
  await expect(incomplete).toHaveAttribute('data-flagged', 'true')
  expect(fake.rows).toHaveLength(0)

  // ADR-041 F3：編輯在右側抽屜；列表不動
  await incomplete.getByTestId('draft-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer).toBeVisible()
  await expect(page.getByTestId('draft-area')).toBeVisible()
  await expect(drawer.getByTestId('drawer-original')).toHaveText('缺格位')
  await drawer.getByTestId('drawer-wi-group').fill('補作業名')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  expect(fake.patches).toHaveLength(1)
  expect(fake.patches[0].content).toMatchObject({ narrative: '缺格位', wi_group: '補作業名' })
})

test('表上有未存檔的修改時擋「寫入工時表」', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ wi_row_id: 'r0', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: null, distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '既有列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  fake.add({ cycle: GM, narrative: '甲' }, { status: 'confirmed', confirmed_by: 'x', confirmed_at: 'x' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'table')
  await expect(page.getByRole('cell', { name: '既有列' })).toBeVisible()
  // 在表上刪掉既有列（本地修改、尚未存檔）
  page.once('dialog', d => d.accept())
  await page.getByRole('row').filter({ hasText: '既有列' }).getByRole('button').last().click()
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  // 經過步驟 3（Level 會再掛載讀工時表的 hook）再回來：未存檔修改不能被伺服器資料蓋掉
  await page.getByTestId('ws-step-5').click()
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByRole('cell', { name: '既有列' })).toHaveCount(0)
  await page.getByTestId('ws-step-2').click()  // 切到步驟 2 再回步驟 4：未存檔修改仍在
  await page.getByTestId('ws-step-4').click()
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('先按「儲存」')
  expect(fake.commits).toHaveLength(0)
})


test('整份存檔不送距離狀態；已確認的距離被後端退回時提示', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ wi_row_id: 'r0', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: null, distance_status: 'confirmed', source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '既有列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  fake.resetAllDistances = true
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'table')
  await expect(page.getByRole('cell', { name: '既有列' })).toBeVisible()
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect(page.getByText('距離狀態已退回未標示')).toBeVisible()
  const sent = (fake.saves[0].rows as Array<Record<string, unknown>>)[0]
  expect('distance_status' in sent).toBe(false)
})

test('編輯草稿不改格位就存：原 cycle 原封保留（含編輯器放不下的多個 M 分量），並提示會被簡化的情況', async ({ page }) => {
  const fake = new FakeDrafts()
  const cm = { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 5 }, g2: { g_code: 'g_simple' },
    m3: { m_components: [{ verb_code: 'm_push', distance_cm: 12 }, { verb_code: 'm_push', distance_cm: 30 }] } }
  fake.add({ cycle: cm, narrative: 'AI 兩段推' }, { source: 'ai_service' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('drawer-simplify')).toBeVisible()
  // 只改距離狀態、不動格位：cycle 原封保留
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  expect(fake.patches[0].content).toMatchObject({ cycle: cm, narrative: 'AI 兩段推', distance_status: 'not_applicable' })
})

test('整份上傳：上傳（綁工時表）→ 欄位對應 → 開始解析 → 進度 → 草稿出現 → 沒草稿的列建空白草稿 → 確認 → 寫入', async ({ page }) => {
  const fake = new FakeDrafts()
  await install(page, fake)
  await enterWorkspace(page)
  await toInput(page)
  await page.getByTestId('input-mode-upload').click()
  await page.getByTestId('upload-open').click()
  await expect(page.getByRole('heading', { name: /匯入 Excel/ })).toBeVisible()
  await page.setInputFiles('input[type=file]',
    { name: 'w5.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('x') })
  await page.locator('label', { hasText: '描述（必）' }).locator('select').selectOption('0')
  await page.getByRole('button', { name: '預覽' }).click()
  await expect(page.getByTestId('import-drafts-confirm')).toBeVisible()
  await page.getByTestId('import-start-parse').click()
  expect(fake.uploadQuery).toBe(`worksheet_id=${WS}`)
  expect(fake.jobBody).toEqual({ rule_set_code: 'MINIMOST_FACTORY_V2', idempotency_key: `workspace:${IMPORT}` })
  await expect(page.getByRole('heading', { name: /匯入 Excel/ })).toHaveCount(0)

  await expect(page.getByTestId('upload-counts')).toContainText('已處理 2／2 列', { timeout: 15_000 })
  await expect(page.getByTestId('upload-missing-row')).toHaveCount(1)
  await expect(page.getByTestId('upload-missing-row')).toContainText('描述超過 2000 字')
  await page.getByTestId('upload-blank-all').click()
  await expect(page.getByTestId('upload-msg')).toContainText('已建立 1 列空白草稿')
  expect(fake.blankRequests).toEqual([['ir2']])
  await expect(page.getByTestId('upload-missing-row')).toHaveCount(0)  // 有草稿了：不再列出，也就不會重複建
  await toDrafts(page)
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  await expect(page.getByTestId('draft-row').nth(1).getByTestId('draft-incomplete')).toBeVisible()

  // 空白草稿解析不完整 → 擋下；刪掉它再確認
  page.once('dialog', d => d.accept())
  await page.getByTestId('draft-row').nth(1).getByTestId('work-pick').check()
  await page.getByTestId('work-batch-delete').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 1 列')
})

test('篩選與批量：待處理／人改過；勾選後標「此動作無距離」（ADR-041 §2.6）', async ({ page }) => {
  const fake = new FakeDrafts()
  const a = fake.add({ cycle: GM, narrative: '甲', to_vocab_id: 'v-place' })
  const b = fake.add({ cycle: GM, narrative: '乙' })
  fake.add({ cycle: GM, narrative: '丙' })
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  fake.stages[b.id] = { human_edit: { outcome: 'done', actor: 'IEC141289', occurred_at: '2026-12-16T02:00:00Z' } }
  await install(page, fake)
  await enterWorkspace(page)
  await expect(page.getByTestId('work-filter-todo')).toContainText('(1)')
  await page.getByTestId('work-filter-todo').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  await expect(page.getByTestId('draft-row').first()).toContainText('缺移動距離')
  await expect(page.getByTestId('work-filter-inferred')).toHaveCount(0)  // ADR-043 D4：推定的位置不再進草稿
  await page.getByTestId('work-filter-edited').click()
  await expect(page.getByTestId('draft-row').first().locator('[data-stage=human_edit]')).toHaveAttribute('data-outcome', 'done')
  await page.getByTestId('work-filter-all').click()
  await page.getByTestId('draft-row').first().getByTestId('work-pick').check()
  await page.getByTestId('work-batch-no-distance').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已把 1 列標成「此動作無距離」')
  expect(fake.patches[0].content).toMatchObject({ narrative: '甲', distance_status: 'not_applicable' })

  expect(fake.patches).toHaveLength(1)
})

test('批量「無距離」只標符合條件的列：缺「到哪裡」的 GM 保持勾選並說明；CM 原地動作可標（ADR-049 T4）', async ({ page }) => {
  const fake = new FakeDrafts()
  const cm = { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 5 }, g2: { g_code: 'g_simple' },
    m3: { m_components: [{ verb_code: 'm_push', distance_cm: 12 }] } }
  fake.add({ cycle: GM, narrative: '有目的地', to_vocab_id: 'v-place' })
  fake.add({ cycle: GM, narrative: '缺目的地甲' })
  fake.add({ cycle: GM, narrative: '缺目的地乙' })
  fake.add({ cycle: cm, narrative: '原地推' })
  await install(page, fake)
  await enterWorkspace(page)
  const btn = page.getByTestId('work-batch-no-distance')
  const rows = page.getByTestId('draft-row')
  await expect(btn).toHaveAttribute('title', /手不移動（原地操作），距離一律算 0/)

  // 只勾缺目的地的列：鈕停用，旁邊說明有幾列、怎麼辦
  await rows.nth(1).getByTestId('work-pick').check()
  await expect(btn).toBeDisabled()
  await expect(page.getByTestId('no-distance-blocked')).toContainText('有 1 列還沒有「到哪裡」，沒辦法標無距離')
  await expect(page.getByTestId('no-distance-blocked')).toContainText('把「到哪裡」選成和「從哪裡」一樣')

  // 四列全勾：只標 2 列（有目的地的 GM、CM），2 列缺目的地的保持勾選
  await rows.nth(0).getByTestId('work-pick').check()
  await rows.nth(2).getByTestId('work-pick').check()
  await rows.nth(3).getByTestId('work-pick').check()
  await expect(btn).toBeEnabled()
  await expect(page.getByTestId('no-distance-blocked')).toContainText('有 2 列還沒有「到哪裡」')
  await btn.click()
  await expect(page.getByTestId('draft-msg')).toContainText('已把 2 列標成「此動作無距離」')
  await expect(page.getByTestId('draft-msg')).toContainText('有 2 列還沒有「到哪裡」')
  expect(fake.patches.map(p => (p.content as { narrative: string }).narrative)).toEqual(['有目的地', '原地推'])
  expect(fake.patches.every(p => (p.content as { distance_status: string }).distance_status === 'not_applicable')).toBe(true)
  await expect(rows.nth(1).getByTestId('work-pick')).toBeChecked()
  await expect(rows.nth(2).getByTestId('work-pick')).toBeChecked()
  await expect(rows.nth(0).getByTestId('work-pick')).not.toBeChecked()
  await expect(rows.nth(3).getByTestId('work-pick')).not.toBeChecked()
  await expect(btn).toBeDisabled()
})

test('抽屜的「此動作無距離」：GM 缺「到哪裡」時選項停用並說明；CM 可選（ADR-049 T4）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '缺目的地' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('drawer-distance-na')).toHaveJSProperty('disabled', true)
  await expect(drawer.getByTestId('drawer-distance-na')).toHaveAttribute('title', /手不移動（原地操作），距離一律算 0/)
  await expect(drawer.getByTestId('drawer-no-distance-blocked')).toContainText('還沒有「到哪裡」，不能標無距離')
  await expect(drawer.getByTestId('drawer-no-distance-blocked')).toContainText('選成和「從哪裡」一樣')
  // 改成控制移動（CM，原地動作）後可標
  await drawer.getByTestId('flow-seq').selectOption('CM')
  await expect(drawer.getByTestId('drawer-distance-na')).toHaveJSProperty('disabled', false)
  await expect(drawer.getByTestId('drawer-no-distance-blocked')).toHaveCount(0)
})

test('降級原因不認得或沒給時，顯示通用說明', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.sentence.status = 'degraded'
  fake.sentence.reason = { error_kind: 'contract_mismatch' }
  await install(page, fake)
  await enterWorkspace(page)
  await toInput(page)
  await page.getByTestId('input-mode-sentence').click()
  await page.getByTestId('sentence-text').fill('右手拿起螺絲')
  await page.getByTestId('sentence-submit').click()
  await expect(page.getByTestId('sentence-result')).toContainText('AI 服務暫時無法使用，已改用規則拆解')
})


test('匯入草稿顯示 Excel 數量的預填依據', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '鎖螺絲', frequency: 2 }, { source: 'imported',
    parse_snapshot: { complete: true, quantity: { excel: 2, rule: '2', applied: true, reason: null } } })
  fake.add({ cycle: GM, narrative: '拿螺絲' }, { source: 'imported',
    parse_snapshot: { complete: true, quantity: { excel: 2, rule: '4', applied: false, reason: 'quantity_target_unclear' } } })
  // 舊 snapshot（ADR-049 前寫入）的原因碼仍要能讀、能顯示
  fake.add({ cycle: GM, narrative: '按壓排線' }, { source: 'imported',
    parse_snapshot: { complete: true, quantity: { excel: 2, rule: '4', applied: false, reason: 'no_process_or_move_place' } } })
  fake.add({ cycle: GM, narrative: '拿起子' }, { source: 'imported',
    parse_snapshot: { complete: true, quantity: { excel: 8, rule: '2', applied: false, reason: 'tool_row' } } })
  fake.add({ cycle: { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', x4: { x_code: 'x_screw_fix', x_seconds: 0 } }, narrative: '鎖附螺絲' }, { source: 'imported',
    parse_snapshot: { complete: true, quantity: { excel: 8, rule: '2', applied: false, reason: 'screw_fix_repeat' },
      repeat_suggestion: { n: 8, slot: 'x4', evidence: '', tool: '起子' } } as never })
  await install(page, fake)
  await enterWorkspace(page)
  const q = page.getByTestId('draft-quantity')
  await expect(q.nth(0)).toContainText('Excel 數量 2：已預填「這一句做幾次」（規則 2）')
  await expect(q.nth(1)).toContainText('看不出數量修飾哪個物件')
  await expect(q.nth(2)).toContainText('（舊紀錄）沒有加工或放置類動作可套用')
  await expect(q.nth(3)).toContainText('未預填「這一句做幾次」（規則 2，這一列是拿取或放回工具，通常只做一次，維持 1 次），請確認次數')
  // 數量只在 Excel：建議的文案不說「句子寫」
  await expect(page.getByTestId('draft-repeat-suggestion')).toContainText('Excel 數量是 8，句子沒有寫數量，可能是鎖 8 顆。要把「鎖附」重複 8 次嗎？')
})


test('AI 回了不認得的代碼：草稿列顯示要逐格核對的提示', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '按壓卡扣' }, { source: 'ai_service',
    parse_snapshot: { complete: true, issues: ['ai_unknown_code', 'ai_candidate_preview'] } } as never)
  fake.add({ cycle: GM, narrative: '拿起螺絲' }, { source: 'manual' })
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  await expect(rows.nth(0).getByTestId('draft-unknown-code')).toContainText('不認得的值')
  await expect(rows.nth(1).getByTestId('draft-unknown-code')).toHaveCount(0)
  // ai_candidate_preview 是系統內部標記（每一列 AI 草稿都有）：不顯示；ai_unknown_code 已有專用提示
  await expect(rows.nth(0).getByTestId('draft-issues')).toHaveCount(0)
  await expect(rows.nth(0)).not.toContainText('ai_candidate_preview')
})

test('AI 拆解提示（ADR-049 D6）：語意不符與疑似重複顯示白話提示與徽章，算待處理但不擋確認，可用「建議看一下」篩出', async ({ page }) => {
  const fake = new FakeDrafts()
  const snap = (...issues: string[]) => ({ complete: true, issues: ['ai_candidate_preview', ...issues] }) as never
  // 盲測案例：Tighten screws 被拆成 m_teartape（撕除）
  fake.add({ cycle: GM, narrative: 'Tighten screws' }, { source: 'ai_service', parse_snapshot: snap('ai_semantic_mismatch:m_teartape') })
  fake.add({ cycle: GM, narrative: 'Tighten screws' }, { source: 'ai_service',
    parse_snapshot: snap('ai_semantic_mismatch:m_teartape', 'ai_possible_duplicate') })
  fake.add({ cycle: GM, narrative: 'Remove the protective film' }, { source: 'ai_service', parse_snapshot: snap() })
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  await expect(rows.nth(0).getByTestId('draft-semantic-mismatch')).toHaveText('這一句沒有「撕」的意思，AI 卻選了「撕除」，請確認動作。')
  await expect(rows.nth(0).getByTestId('work-issue-ai_semantic_mismatch')).toHaveText('需要審核')
  await expect(rows.nth(0).getByTestId('draft-possible-duplicate')).toHaveCount(0)
  await expect(rows.nth(1).getByTestId('draft-possible-duplicate')).toHaveText('跟上一個動作一模一樣，可能重複了，要保留嗎？')
  await expect(rows.nth(1).getByTestId('work-issue-ai_possible_duplicate')).toHaveText('疑似重複')
  await expect(rows.nth(2).getByTestId('draft-semantic-mismatch')).toHaveCount(0)  // Remove film 選 m_teartape：不標
  await expect(rows.nth(2).getByTestId('work-issue-ai_semantic_mismatch')).toHaveCount(0)
  // 內部代碼不外露、不進「其他備註」
  await expect(rows.nth(0).getByTestId('draft-issues')).toHaveCount(0)
  await expect(rows.nth(0)).not.toContainText('m_teartape')
  // 只提示、不擋確認，但算待處理（ADR-041 追記 2026-12-30）：頁首與篩選都是 2；「被擋下」篩選只看擋下的（沒有）
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 2')
  await expect(page.getByTestId('draft-counts')).toHaveAttribute('title', '待處理＝有問題、不處理就無法確認的列，或系統建議你看一下的列（後者不會擋住確認）')
  await expect(page.getByTestId('work-filter-todo')).toContainText('(2)')
  await expect(page.getByTestId('work-filter-blocked')).toHaveCount(0)
  await expect(page.getByTestId('work-filter-review')).toContainText('建議看一下 (2)')
  await page.getByTestId('work-filter-review').click()
  await expect(rows).toHaveCount(2)
})

test('數量提示（ADR-049 A4）：用工具鎖 N 顆顯示三個鈕（採用／改成這一句做 N 次／略過），一次拿 N 個可略過；處理過就不再顯示', async ({ page }) => {
  const fake = new FakeDrafts()
  const CM_FIX = { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', x4: { x_code: 'x_screw_fix', x_seconds: 0 } }
  const snap = (extra: Record<string, unknown>) => ({ complete: true, issues: ['ai_candidate_preview'], ...extra }) as never
  const sug = { n: 8, slot: 'x4', evidence: '用起子鎖 8 顆', tool: '起子' }
  fake.add({ cycle: CM_FIX, narrative: '鎖附螺絲', frequency: 12 }, { source: 'ai_service', parse_snapshot: snap({ repeat_suggestion: sug }) })
  fake.add({ cycle: CM_FIX, narrative: '鎖附螺絲' }, { source: 'ai_service', parse_snapshot: snap({ repeat_suggestion: sug }) })
  fake.add({ cycle: CM_FIX, narrative: '鎖附螺絲' }, { source: 'ai_service', parse_snapshot: snap({ repeat_suggestion: sug }) })
  fake.add({ cycle: GM, narrative: '拿螺絲' }, { source: 'ai_service', parse_snapshot: snap({ object_count: { n: 4, evidence: '一次拿 4 個' } }) })
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  const first = rows.nth(0)
  await expect(first.getByTestId('draft-repeat-suggestion')).toContainText('句子寫「用起子鎖 8 顆」，可能是拿一次工具、鎖 8 顆。要把「鎖附」重複 8 次嗎？')
  await expect(first.getByTestId('repeat-adopt')).toHaveText('採用：「鎖附」重複 8 次，並把「這一句做幾次」由 12 改成 1')  // 兩者會相乘
  await expect(rows.nth(1).getByTestId('repeat-adopt')).toHaveText('採用：「鎖附」重複 8 次')
  await expect(first.getByTestId('repeat-as-frequency')).toHaveText('不採用，將目前的 12 次改成 8 次')  // 已有不同值：顯示目前值
  await expect(rows.nth(1).getByTestId('repeat-as-frequency')).toHaveText('不採用，改成這一句做 8 次')
  await expect(first.getByTestId('repeat-skip')).toHaveText('略過')
  await expect(first.getByTestId('work-issue-repeat_suggestion')).toBeVisible()
  await expect(rows.nth(3).getByTestId('draft-object-count')).toContainText('句子寫「一次拿 4 個」，但標準 WI 一次只能拿一個')
  await expect(rows.nth(3).getByTestId('repeat-adopt')).toHaveCount(0)
  // 只提示、不擋確認，但算待處理；也進「建議看一下」篩選
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 4')
  await expect(page.getByTestId('work-filter-todo')).toContainText('(4)')
  await expect(page.getByTestId('work-filter-review')).toContainText('建議看一下 (4)')
  // 採用：把 X 格的 repeat_count 設成 N、這一句做幾次設回 1；提示消失
  await first.getByTestId('repeat-adopt').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  expect(fake.patches[0]).toMatchObject({ content: { frequency: 1, cycle: { seq: 'CM', x4: { x_code: 'x_screw_fix', repeat_count: 8 } } } })
  await expect(rows.nth(0).getByTestId('draft-repeat-suggestion')).toHaveCount(0)
  // 不採用，改成這一句做 N 次：只改 frequency
  await rows.nth(1).getByTestId('repeat-as-frequency').click()
  await expect.poll(() => fake.patches.length).toBe(2)
  expect(fake.patches[1]).toMatchObject({ content: { frequency: 8 } })
  expect((fake.patches[1].content as { cycle: { x4: Record<string, unknown> } }).cycle.x4.repeat_count).toBeUndefined()
  // 略過：只記下來（不改內容）
  await rows.nth(2).getByTestId('repeat-skip').click()
  await expect.poll(() => fake.dismissCalls).toEqual([{ id: 'd3', code: 'repeat_suggestion' }])
  expect(fake.patches.length).toBe(2)
  await expect(page.getByTestId('draft-repeat-suggestion')).toHaveCount(0)
  // 一次拿 N 個：略過
  await page.getByTestId('object-count-skip').click()
  await expect.poll(() => fake.dismissCalls.at(-1)).toEqual({ id: 'd4', code: 'object_count' })
  await expect(page.getByTestId('draft-object-count')).toHaveCount(0)
  await expect(page.getByTestId('work-filter-review')).toContainText('建議看一下 (0)')
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 0')  // 處理完提示，待處理跟著歸零
  await expect(page.getByTestId('work-filter-todo')).toContainText('(0)')
})

test('一次只能拿一個（ADR-049 2026-12-31）：「一次拿 N 個」採用＝只改「這一句做幾次」（同句沒有別的列時只改這一列）；選了「拿取(收集)」的手動列與改過的列也提示、可略過、不擋確認', async ({ page }) => {
  const fake = new FakeDrafts()
  const COLLECT = { ...GM, g2: { g_code: 'g_pick_collect' } }
  const ai = (extra: Record<string, unknown> = {}) => ({ source: 'ai_service', parse_snapshot: { complete: true, issues: [], ...extra } }) as never
  const four = { object_count: { n: 4, evidence: '一次拿 4 個' } }
  fake.add({ cycle: GM, narrative: '甲', frequency: 1 }, ai(four))
  fake.add({ cycle: GM, narrative: '乙', frequency: 1 }, ai(four))
  fake.add({ cycle: COLLECT, narrative: '丙', frequency: 1 }, ai(four))  // 兩個提示都有
  fake.add({ cycle: COLLECT, narrative: '丁' })  // 手動新增：沒有解析快照
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  await expect(rows.nth(0).getByTestId('draft-object-count')).toContainText('建議把「這一句做幾次」設成 4')
  await expect(rows.nth(0).getByTestId('object-count-adopt')).toHaveText('採用：這一句做 4 次')
  await expect(rows.nth(0).getByTestId('draft-multi-pickup')).toHaveCount(0)
  // 次數只由第一個提示說，第二個只說改選動作
  await expect(rows.nth(2).getByTestId('draft-object-count')).toContainText('設成 4')
  await expect(rows.nth(2).getByTestId('draft-multi-pickup')).toContainText(zhTW.workbench.drafts.multiPickup)
  await expect(rows.nth(2).getByTestId('draft-multi-pickup')).not.toContainText('這一句做幾次')
  await expect(rows.nth(3).getByTestId('draft-multi-pickup')).toContainText('標準 WI 一次只能拿一個')
  await expect(rows.nth(3).getByTestId('work-issue-multi_pickup')).toHaveText('選了一次拿多個')
  await expect(rows.nth(3).getByTestId('draft-object-count')).toHaveCount(0)
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 4')
  await expect(page.getByTestId('work-filter-review')).toContainText('建議看一下 (4)')
  await page.screenshot({ path: test.info().outputPath('one-object-hints.png'), fullPage: true })
  // 採用：只改 frequency，cycle 不動；「拿取(收集)」的提示不因為改過內容而消失
  await expect(rows.nth(2).getByTestId('object-count-plan')).toHaveCount(0)
  await rows.nth(2).getByTestId('object-count-adopt').click()
  await expect.poll(() => fake.adoptCalls).toEqual([{ id: 'd3', expected: ['d3'] }])
  await expect(page.getByTestId('draft-msg')).toHaveText('已改 1 列（第 3 列），都改成做 4 次。')
  expect(fake.drafts[2].content).toMatchObject({ frequency: 4, narrative: '丙', cycle: COLLECT })
  await expect(rows.nth(2).getByTestId('draft-object-count')).toHaveCount(0)
  await expect(rows.nth(2).getByTestId('draft-multi-pickup')).toContainText('標準 WI 一次只能拿一個')
  // 略過手動列：記下來、不改內容；標籤與說明都消失
  await rows.nth(3).getByTestId('multi-pickup-skip').click()
  await expect.poll(() => fake.dismissCalls).toEqual([{ id: 'd4', code: 'multi_pickup' }])
  await expect(rows.nth(3).getByTestId('draft-multi-pickup')).toHaveCount(0)
  await expect(rows.nth(3).getByTestId('work-issue-multi_pickup')).toHaveCount(0)
  expect(fake.patches.length).toBe(0)
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 3')
  // 還有提示也不擋確認；次數沒確認的會再問一次（2027-01-02 裁決第 5 題）
  page.once('dialog', d => d.accept())
  const confirmed = page.waitForResponse(r => r.url().endsWith('/work-rows/confirm'))
  await page.getByTestId('draft-confirm-all').click()
  expect((await confirmed).status()).toBe(200)
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 4 列')
})

test('抽屜：G 格選「拿取(收集)」時在該欄旁顯示同一句提醒，改選別的就消失，不擋套用', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '甲' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await drawer.getByTestId('flow-item-G').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await expect(modal).toBeVisible()
  await expect(modal.getByTestId('g-multi-pickup')).toHaveCount(0)
  const pick = modal.locator('select').first()
  await pick.selectOption('g_pick_collect')
  const note = modal.getByTestId('g-multi-pickup')
  await expect(note).toHaveText(zhTW.workbench.drafts.multiPickup)
  await page.screenshot({ path: test.info().outputPath('drawer-multi-pickup.png') })
  await pick.selectOption('g_simple')
  await expect(note).toHaveCount(0)
  await pick.selectOption('g_pick_collect')
  await modal.getByRole('button', { name: '✕' }).click()
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  expect(fake.patches[0]).toMatchObject({ content: { cycle: { g2: { g_code: 'g_pick_collect' } } } })
  await expect(page.getByTestId('draft-multi-pickup')).toContainText('標準 WI 一次只能拿一個')  // 表上也提示（人改過的列）
})

test('拆解備註：已知代碼轉白話（帶位置尾巴也認得），不認得的歸「其他備註」，不顯示代碼', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '甲' }, { source: 'ai_service', parse_snapshot: {
    complete: true, issues: ['ai_candidate_preview', 'text_truncated:object', 'blank_from_import', 'zzz_future_code', 'yyy_other'] } } as never)
  await install(page, fake)
  await enterWorkspace(page)
  const note = page.getByTestId('draft-row').first().getByTestId('draft-issues')
  await expect(note).toContainText('有文字太長，已截斷')
  await expect(note).toContainText('匯入的空白列，還沒拆解')
  await expect(note).toContainText('其他備註')
  await expect(note.getByText('其他備註')).toHaveCount(1)  // 兩個不認得的只列一次
  for (const code of ['ai_candidate_preview', 'text_truncated', 'zzz_future_code']) await expect(note).not.toContainText(code)
})

test('「還沒算過」不掛藍標；只有算過又改了的才標「資料改過」；待處理數字與頂端一致', async ({ page }) => {
  const fake = new FakeDrafts()
  const a = fake.add({ cycle: GM, narrative: '還沒算' })
  const b = fake.add({ cycle: GM, narrative: '算過又改' })
  const c = fake.add({ cycle: GM, narrative: '舊版後端的過期（沒有 reason）' })
  const d = fake.add({ cycle: GM, narrative: '缺距離' })
  fake.extraIssues[a.id] = [{ code: 'compute_stale', severity: 'auto', field: null, detail: { reason: 'never_computed' } }]
  fake.extraIssues[b.id] = [{ code: 'compute_stale', severity: 'auto', field: null, detail: {} }]
  fake.extraIssues[c.id] = [{ code: 'compute_stale', severity: 'auto', field: null, detail: {} }]
  fake.extraIssues[d.id] = [{ code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  await expect(rows.nth(0).getByTestId('work-issue-compute_stale')).toHaveCount(0)
  await expect(rows.nth(1).getByTestId('work-issue-compute_stale')).toBeVisible()
  await expect(rows.nth(2).getByTestId('work-issue-compute_stale')).toBeVisible()
  await expect(page.getByTestId('work-never-computed')).toContainText('有 1 列還沒計算工時')
  await expect(page.getByTestId('work-filter-stale')).toContainText('(2)')
  // 自動重算的（compute_stale）不算「待處理」：這裡沒有 AI 提示、被退回的草稿或有問題的已寫入列，所以頁首與篩選都是 1
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 1')
  await expect(page.getByTestId('work-filter-todo')).toContainText('(1)')
  await expect(page.getByTestId('work-filter-todo')).toHaveAttribute('title', '有問題要處理的列，或系統建議你看一下的列（只需要看一下的列不會擋住確認）')
})

test('確認全部被擋：依原因分組列出幾列與處理方式；去處理：跳步驟 3／只篩出該組；無距離鈕只在勾到缺距離的列時突顯', async ({ page }) => {
  const fake = new FakeDrafts()
  const ids = ['甲', '乙', '丙', '丁', '戊'].map(n => fake.add({ cycle: GM, narrative: n, to_vocab_id: 'v-place' }))
  fake.extraIssues[ids[0].id] = [{ code: 'object_not_zoned', severity: 'block', field: 'object_vocab_id', detail: { vocab_ids: ['v1'] } }]
  fake.extraIssues[ids[1].id] = [{ code: 'object_not_zoned', severity: 'block', field: 'object_vocab_id', detail: { vocab_ids: ['v1'] } },
    { code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  fake.extraIssues[ids[2].id] = [{ code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  const btn = page.getByTestId('work-batch-no-distance')
  await expect(btn).toHaveAttribute('title', /距離一律算 0/)
  await expect(page.getByTestId('no-distance-help')).toContainText('標此動作無距離')
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('blocked-summary')).toBeVisible()
  await expect(page.getByTestId('blocked-group-object_not_zoned')).toContainText('2 列：用到的物件還沒指定區域')
  await expect(page.getByTestId('blocked-group-distance_missing')).toContainText('2 列：缺移動距離')
  await expect(page.getByTestId('blocked-group-distance_missing')).toContainText('標此動作無距離')
  await expect(page.getByTestId('work-filter-blocked')).toContainText('(3)')  // 甲乙丙三列（乙兩個原因，只算一列）

  // 缺距離：只篩出那 2 列；只有勾到缺距離的列時，「無距離」鈕才突顯
  await page.getByTestId('blocked-go-distance_missing').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  await expect(btn).not.toHaveAttribute('data-emphasis', 'true')
  await page.getByTestId('draft-row').nth(1).getByTestId('work-pick').check()
  await expect(btn).toHaveAttribute('data-emphasis', 'true')
  await page.getByTestId('draft-row').nth(1).getByTestId('work-pick').uncheck()
  await page.getByTestId('blocked-focus-clear').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(3)
  await page.getByTestId('draft-row').nth(0).getByTestId('work-pick').check()  // 甲：只有未指定區域，沒有缺距離
  await expect(btn).toBeEnabled()
  await expect(btn).not.toHaveAttribute('data-emphasis', 'true')

  // 物件未指定區域：跳步驟 3
  await page.getByTestId('blocked-go-object_not_zoned').click()
  await expect(page.getByTestId('substep-zoning-panel')).toBeVisible()
})


test('抽屜的「已核對，沒問題」：不改內容就放行不認得的代碼，確認全部不再被擋', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '按壓卡扣', distance_status: 'not_applicable' }, { source: 'ai_service',
    parse_snapshot: { complete: true, issues: ['ai_unknown_code'] } } as never)
  fake.add({ cycle: GM, narrative: '拿起螺絲', distance_status: 'not_applicable' }, { source: 'manual' })
  await install(page, fake)
  await enterWorkspace(page)
  await expect(page.getByTestId('draft-row').nth(0).getByTestId('draft-unknown-code')).toBeVisible()
  // 沒有這個提示的列，抽屜裡沒有核對區
  await page.getByTestId('draft-edit').nth(1).click()
  await expect(page.getByTestId('drawer-unknown-code')).toHaveCount(0)
  await page.getByTestId('row-drawer-prev').click()
  const box = page.getByTestId('drawer-unknown-code')
  await expect(box).toContainText('不認得的值')
  await box.getByTestId('drawer-review').click()
  await expect(page.getByTestId('drawer-msg')).toContainText('已核對')
  expect(fake.reviewedCalls).toHaveLength(1)
  await expect(box).toHaveCount(0)  // 提示消失（重讀 work-rows 後）
  await expect(page.getByTestId('drawer-apply')).toBeDisabled()  // 內容沒動，不是套用
  expect(fake.patches).toHaveLength(0)
  await expect(page.getByTestId('draft-row').nth(0).getByTestId('draft-unknown-code')).toHaveCount(0)
})


test('有未存檔修改時返回清單：確認離開後再打開同一份，修改不會復活', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ wi_row_id: 'r0', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: null, distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '既有列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  await install(page, fake)
  await enterWorkspace(page)
  page.on('dialog', d => void d.accept())  // 刪列確認與「放棄修改」確認都接受
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'table')
  await page.getByRole('row').filter({ hasText: '既有列' }).getByRole('button').last().click()
  await expect(page.getByRole('cell', { name: '既有列' })).toHaveCount(0)
  await page.getByRole('button', { name: '← 返回工時表清單' }).click()
  // 清單會自動選回剛開的那份（右側標題同名）：點清單列本身
  await page.getByTestId('case-row-sku').filter({ hasText: '工作區測試' }).click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await page.getByTestId('ws-step-4').click()
  await openSection(page, 'table')
  await expect(page.getByRole('cell', { name: '既有列' })).toBeVisible()
  await expect(page.getByTestId('ws-unsaved')).toHaveCount(0)
})


test('GM 沒有「到哪裡」：列上顯示「待補：到哪裡」；舊快照的推定標記不再顯示（ADR-043 D4）', async ({ page }) => {
  const fake = new FakeDrafts()
  const a = fake.add({ cycle: GM, narrative: '拿螺絲', from_vocab_id: 'v-bin' }, { source: 'ai_service',
    parse_snapshot: { complete: true, dropped_inferred: { to: '手' },
      kind_mismatch: { object: { text: '料盒', vocab_id: 'v-bin', kind: 'place' } }, objects: {
      from_vocab_id: { text: '料盒', vocab_id: 'v-bin', candidate: true, inferred: true } } } } as never)
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'to_vocab_id', detail: { reason: 'to_missing' } }]
  await install(page, fake)
  await enterWorkspace(page)
  const row = page.getByTestId('draft-row').first()
  await expect(row.getByTestId('work-issue-distance_missing')).toHaveText('待補：到哪裡')
  await expect(row.getByTestId('draft-inferred')).toHaveCount(0)
  // 解析出的文字對到的物件類別不能放這一格（ADR-043）：列上說明為什麼沒填
  await expect(row.getByTestId('draft-kind-mismatch')).toContainText('「料盒」，但它是地點，不能當目標物')
})


test('草稿用到詞彙清單裡沒有的候選物件：重讀詞彙一次，預覽句顯示物件名（BL-ENG-27 驗收）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: null, object_vocab_id: 'v-new' }, { source: 'ai_service' } as never)
  let vocabCalls = 0
  await install(page, fake)
  await page.route('**/api/v2/vocab**', (route) => {
    vocabCalls += 1
    // 第一次讀還沒有（解析時才在後端建出），第二次就有了
    return route.fulfill({ json: vocabCalls === 1 ? [] : [{ id: 'v-new', kind: 'part', name_zh: '新物件甲', status: 'candidate' }] })
  })
  await enterWorkspace(page)
  await expect(page.getByTestId('draft-narr').first()).toContainText('新物件甲')
  await expect.poll(() => vocabCalls).toBe(2)
})


test('右側抽屜：上一列／下一列切換、未套用的修改要先確認、處理紀錄分頁、Esc 關閉（ADR-041 F3）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '第一列' })
  fake.add({ cycle: GM, narrative: '第二列' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').first().click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('第 1 列')
  await expect(drawer.getByTestId('row-drawer-prev')).toBeDisabled()
  await drawer.getByTestId('row-drawer-next').click()
  await expect(drawer.getByTestId('drawer-original')).toHaveText('第二列')
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 沒改東西不能套用
  // 改了沒套用就切換：先問；按取消留在這一列
  await drawer.getByTestId('drawer-wi-group').fill('改了')
  page.once('dialog', d => d.dismiss())
  await drawer.getByTestId('row-drawer-prev').click()
  await expect(drawer.getByTestId('drawer-original')).toHaveText('第二列')
  // 處理紀錄
  await drawer.getByTestId('row-drawer-tab-history').click()
  await expect(drawer.getByTestId('row-history-item')).toHaveCount(2)
  await expect(drawer.getByTestId('row-history-item').first()).toContainText('人工修改')
  await expect(drawer.getByTestId('row-history-item').first()).toContainText('作業名稱')
  // Esc 關閉（有未套用的修改：確認放棄）
  page.once('dialog', d => d.accept())
  await page.keyboard.press('Escape')
  await expect(drawer).toHaveCount(0)
  expect(fake.patches).toHaveLength(0)
})


test('抽屜裡開格位視窗時按 Esc 只關格位視窗；草稿在抽屜開著時被刪 → 顯示已不在', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '只有一列' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').first().click()
  const drawer = page.getByTestId('row-drawer')
  await drawer.getByTestId('flow-item-G').getByTitle('G 取得').click()
  await expect(page.getByRole('heading', { name: 'G 取得' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('heading', { name: 'G 取得' })).toHaveCount(0)
  await expect(drawer).toBeVisible()
  // 列表上刪掉這一列（抽屜不動；畫面夠寬時列表右側的按鈕不被抽屜蓋住）
  await page.setViewportSize({ width: 2200, height: 900 })
  page.once('dialog', d => d.accept())
  await page.getByTestId('draft-row').first().getByTestId('work-pick').check()
  await page.getByTestId('work-batch-delete').click()
  await expect(drawer.getByTestId('drawer-gone')).toBeVisible()
})

test('被擋下 → 處理好 → 再確認成功：篩選回到全部、表不會看起來是空的', async ({ page }) => {
  const fake = new FakeDrafts()
  const a = fake.add({ cycle: GM, narrative: '要標距離' })
  fake.add({ cycle: GM, narrative: '沒問題' })
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('work-filter-blocked')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  fake.extraIssues[a.id] = []  // 例：在抽屜標了距離狀態
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 2 列')
  await expect(page.getByTestId('work-filter-blocked')).toHaveCount(0)
  await expect(page.getByTestId('work-filter-all')).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('work-row')).toHaveCount(2)
})


test('每列的刪除鈕：草稿問一次後刪掉；已寫入的列只從表上移除，按儲存才生效；五點說明可展開（Howard 2026-12-22）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '甲動作' })
  fake.add({ cycle: GM, narrative: '乙動作' })
  fake.rows.push({ wi_row_id: 'r0', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: '上料', distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '既有列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  fake.rows.push({ wi_row_id: 'r1', seq_no: 2, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: '上料', distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '第二列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  await install(page, fake)
  await enterWorkspace(page)

  // 五點說明：預設收起，點開後看得到五個步驟與五種顏色
  const help = page.getByTestId('dots-help')
  await expect(help).not.toHaveAttribute('open', '')
  await help.getByText('這五個點是什麼？').click()
  await expect(help).toHaveAttribute('open', '')
  await expect(help).toContainText('AI 拆解')
  await expect(help).toContainText('對應物件名稱')
  await expect(help).toContainText('改用備援方式完成')

  // 草稿列：先問，取消就不刪；確認後少一列
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  const asked: string[] = []
  page.once('dialog', d => { asked.push(d.message()); void d.dismiss() })
  await page.getByTestId('draft-row').first().getByTestId('row-delete').click()
  await expect.poll(() => asked.length).toBe(1)
  expect(asked[0]).toContain('甲動作')
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  page.once('dialog', d => { asked.push(d.message()); void d.accept() })
  await page.getByTestId('draft-row').first().getByTestId('row-delete').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  await expect(page.getByTestId('draft-msg')).toContainText('已刪除這列草稿')

  // 已寫入的列：只在表上移除，按「儲存」才送出
  page.once('dialog', d => void d.accept())
  await page.getByTestId('work-row').first().getByTestId('row-delete').click()
  await expect(page.getByTestId('work-row')).toHaveCount(1)
  await expect(page.getByTestId('draft-msg')).toContainText('按「儲存」才生效')
  expect(fake.saves).toHaveLength(0)
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect.poll(() => fake.saves.length).toBe(1)
  expect(fake.saves[0].rows as unknown[]).toHaveLength(1)
})

test('已寫入的列在右側抽屜改：套用只改表上（未存檔），按儲存才送出（ADR-041 F4c）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ wi_row_id: 'r0', seq_no: 1, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: 'v-place', tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: '上料', distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: '既有列', narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('work-row').first().getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('工時表')
  await expect(drawer.getByTestId('drawer-wi-group')).toHaveValue('上料')
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await drawer.getByTestId('drawer-wi-group').fill('上料與檢查')
  await drawer.getByTestId('drawer-simo').fill('S1')
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  await expect(page.getByTestId('ws-unsaved')).toBeVisible()
  expect(fake.saves).toHaveLength(0)
  await drawer.getByTestId('row-drawer-close').click()
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect.poll(() => fake.saves.length).toBe(1)
  const sent = (fake.saves[0].rows as Array<Record<string, unknown>>)[0]
  expect(sent).toMatchObject({ wi_group: '上料與檢查', simo_group_id: 'S1', distance_status: 'not_applicable' })
})

test('抽屜有未套用的修改時，從表上點另一列「編輯」先問；取消就留在原列', async ({ page }) => {
  const fake = new FakeDrafts()
  const mk = (id: string, n: number, g: string) => ({ wi_row_id: id, seq_no: n, hand: 'RH', sub_activity: null, key_parts: null,
    object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
    simo_group_id: null, wi_group: g, distance_status: null, source_module_id: null, source_module_version: null,
    cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: `列${n}`, narrative_en: null,
      slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null })
  fake.rows.push(mk('r0', 1, '甲'), mk('r1', 2, '乙'))
  fake.add({ cycle: GM, narrative: '草稿' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.setViewportSize({ width: 2200, height: 900 })
  await page.getByTestId('work-row').nth(0).getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await drawer.getByTestId('drawer-wi-group').fill('改了')
  page.once('dialog', d => d.dismiss())
  await page.getByTestId('work-row').nth(1).getByTestId('work-edit').click()
  await expect(drawer.getByTestId('drawer-wi-group')).toHaveValue('改了')
  page.once('dialog', d => d.dismiss())
  await page.getByTestId('draft-row').first().getByTestId('draft-edit').click()
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('工時表')
  page.once('dialog', d => d.accept())
  await page.getByTestId('draft-row').first().getByTestId('draft-edit').click()
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('草稿')
})


test('步驟 4 分成可收合的分區，頁首「現在要做」指出下一個動作；做完才顯示可以往下（Howard 2026-12-17）', async ({ page }) => {
  const fake = new FakeDrafts()
  const a = fake.add({ cycle: GM, narrative: '要標距離' })
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'distance_status', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  // 有事要做的分區展開、其餘收合
  await expect(page.getByTestId('section-confirm')).toHaveAttribute('data-open', 'true')
  await expect(page.getByTestId('section-confirm-count')).toHaveText('1')
  await expect(page.getByTestId('section-outline')).toHaveAttribute('data-open', 'false')
  await expect(page.getByTestId('section-table')).toHaveAttribute('data-open', 'false')
  // 現在要做：先處理被擋下的那一列；還沒完成時下一步旁有提示
  await expect(page.getByTestId('ws-guide')).toHaveAttribute('data-state', 'todo')
  await expect(page.getByTestId('ws-guide')).toContainText('有問題的草稿 1 列')
  await expect(page.getByTestId('ws-next-hint')).toBeVisible()
  // 收合再展開
  await page.getByTestId('section-confirm-toggle').click()
  await expect(page.getByTestId('section-confirm')).toHaveAttribute('data-open', 'false')
  await expect(page.getByTestId('draft-row')).toBeHidden()  // 收起只隱藏，不卸載（篩選與勾選不會不見）
  await page.getByTestId('section-confirm-toggle').click()
  await expect(page.getByTestId('draft-row')).toBeVisible()
  // 切到別的步驟再回來，分區維持使用者的選擇
  await page.getByTestId('section-outline-toggle').click()
  await page.getByTestId('ws-step-5').click()
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('section-outline')).toHaveAttribute('data-open', 'true')
  // 處理好、確認全部之後：這一步完成，頁首出現往下一步的按鈕
  fake.extraIssues[a.id] = []
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toContainText('已寫入 1 列')
  await expect(page.getByTestId('ws-guide')).toHaveAttribute('data-state', 'done')
  await page.getByTestId('ws-guide-next').click()
  await expect(page.getByTestId('ws-step-5')).toHaveAttribute('aria-selected', 'true')
  // 步驟 5 不標完成，只給指示（ADR-041 F4a）
  await expect(page.getByTestId('ws-guide')).toHaveAttribute('data-state', 'info')
  await expect(page.getByTestId('ws-next-hint')).toHaveCount(0)
})


test('有待處理時分區一定展開，即使之前在別份工時表把它收起來', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '待確認' })
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('section-confirm-toggle').click()
  await expect(page.getByTestId('section-confirm')).toHaveAttribute('data-open', 'false')
  await page.getByTestId('ws-step-5').click()
  await page.getByTestId('ws-step-4').click()
  await expect(page.getByTestId('section-confirm')).toHaveAttribute('data-open', 'true')  // 還有待確認的列
})


test('從哪裡／目標物／元件／到哪裡改成點選開視窗搜尋：中英文都能搜、鍵盤選、可清除、Esc 只關視窗', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '只有一列' })
  await install(page, fake)
  await page.route('**/api/v2/vocab**', (route) => route.fulfill({ json: [
    { id: 'v-a', kind: 'place', name_zh: '料架', name_en: 'Rack', status: 'active' },
    { id: 'v-b', kind: 'place', name_zh: '料盒', name_en: 'Bin', status: 'active' },
    { id: 'v-c', kind: 'place', name_zh: '工具架', name_en: 'Tool rack', status: 'candidate' },
    { id: 'v-d', kind: 'hand', name_zh: '左手', name_en: 'Left hand', status: 'active' },
  ] }))
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').first().click()
  const drawer = page.getByTestId('row-drawer')
  await drawer.getByTestId('picker-from').click()
  const dlg = page.getByTestId('picker-dialog')
  await expect(dlg.getByTestId('picker-option')).toHaveCount(4)  // 從哪裡可選地點、零件、工具、手（ADR-043 D2）
  await dlg.getByTestId('picker-search').fill('rack')            // 英文也比對
  await expect(dlg.getByTestId('picker-option')).toHaveCount(2)
  await expect(dlg.getByTestId('picker-option').last()).toContainText('候選')
  // 「rack」：料架（Rack）與工具架（Tool rack）都中；開頭符合的料架排第一，往下一格是工具架
  await expect(dlg.getByTestId('picker-option').first()).toContainText('料架')
  await dlg.getByTestId('picker-search').press('ArrowDown')
  await dlg.getByTestId('picker-search').press('Enter')
  await expect(dlg).toHaveCount(0)
  await expect(drawer.getByTestId('picker-from')).toHaveText('工具架')
  await expect(drawer.getByTestId('picker-from')).toBeFocused()  // 焦點回到觸發按鈕
  // 找不到就新增
  await drawer.getByTestId('picker-from').click()
  await page.getByTestId('picker-search').fill('新料區')
  await expect(page.getByTestId('picker-create')).toContainText('新增「新料區」')
  await page.keyboard.press('Escape')
  // 清除
  await drawer.getByTestId('picker-from-clear').click()
  await expect(drawer.getByTestId('picker-from')).toHaveText('從哪裡')
  // 從哪裡空著不是缺資料：預覽句不寫「從…」，格下提示起點用目標物的位置
  await expect(drawer.getByTestId('flow-from-implicit')).toHaveCount(0)  // 這一列沒有目標物
  // Esc 只關視窗，抽屜還在
  await drawer.getByTestId('picker-to').click()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('picker-dialog')).toHaveCount(0)
  await expect(drawer).toBeVisible()
  // 元件只能是零件：地點與手都不列
  await drawer.getByTestId('picker-component').click()
  await expect(page.getByTestId('picker-dialog').getByTestId('picker-option')).toHaveCount(0)
  await page.keyboard.press('Escape')
})

test('從哪裡空著：預覽句不寫「從…」，格下提示起點用目標物的位置（Howard 2026-12-21）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: null, object_vocab_id: 'v-drv' } as never)
  await install(page, fake)
  await page.route('**/api/v2/vocab**', (route) => route.fulfill({ json: [
    { id: 'v-drv', kind: 'tool', name_zh: '電動起子', name_en: 'Electric screwdriver', status: 'active' },
  ] }))
  await enterWorkspace(page)
  const narr = page.getByTestId('draft-narr').first()
  await expect(narr).toContainText('「電動起子」')
  await expect(narr).not.toContainText('從')
  await page.getByTestId('draft-edit').first().click()
  await expect(page.getByTestId('row-drawer').getByTestId('flow-from-implicit')).toHaveText('空著＝從目標物所在處拿')
})


const writtenRow = (id: string, seq: number, narr: string, src: Record<string, unknown> = {}) => ({
  wi_row_id: id, seq_no: seq, hand: 'RH', sub_activity: null, key_parts: null,
  object_vocab_id: null, from_vocab_id: null, to_vocab_id: null, tool_vocab_id: null, frequency: 1,
  simo_group_id: null, wi_group: null, distance_status: null, source_module_id: null, source_module_version: null,
  cycle: { seq_kind: 'GM', total_tmu: 10, total_seconds: 0.36, narrative: narr, narrative_en: null,
    slot_inputs: GM, rule_set_id: 'rs-1', breakdown: [] }, level: null, lb_tags: null, ...src,
})

test('一句話拆成多個動作：依原話分組，組標題有原話、列號、動作數；可收起展開；篩選與勾選整組（Howard 驗收 1）', async ({ page }) => {
  const fake = new FakeDrafts()
  const src = { source_text: 'Scan Sled SN*6', source_row_no: 3 }
  const a = fake.add({ cycle: GM, narrative: '拿起掃描槍' }, { group_key: 'g-scan', source: 'rule_based', ...src })
  fake.add({ cycle: GM, narrative: '掃描序號' }, { group_key: 'g-scan', source: 'rule_based', ...src })
  fake.add({ cycle: GM, narrative: '放回掃描槍' }, { group_key: 'g-scan', source: 'rule_based', ...src })
  fake.add({ cycle: GM, narrative: '蓋上上蓋' }, { source: 'rule_based', source_text: 'Top cover', source_row_no: 24 })
  fake.add({ cycle: GM, narrative: '手動加的動作' })
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'a0', detail: {} }]
  fake.rows.push(writtenRow('w1', 1, '已寫甲', { source_text: 'Pick up Rear Backplane', source_group_key: 'g-w', source_row_no: 41 }))
  fake.rows.push(writtenRow('w2', 2, '已寫乙', { source_text: 'Pick up Rear Backplane', source_group_key: 'g-w', source_row_no: 41 }))
  await install(page, fake)
  await enterWorkspace(page)

  // 三組多列的：已寫入的兩列一組、草稿三列一組；單列與人工新增不做標題
  const heads = page.getByTestId('work-group-head')
  await expect(heads).toHaveCount(2)
  const scan = page.locator('[data-testid="work-group"][data-group-key="g-scan"]')
  await expect(scan.getByTestId('work-group-source')).toHaveText('原話：Scan Sled SN*6')
  await expect(scan.getByTestId('work-group-rowno')).toHaveText('Excel 第 3 列')
  await expect(scan.getByTestId('work-group-count')).toHaveText('3 個動作')
  await expect(scan.getByTestId('work-group-total')).toHaveText('合計 —')  // 草稿還沒算 TMU
  const written = page.locator('[data-testid="work-group"][data-group-key="g-w"]')
  await expect(written.getByTestId('work-group-total')).toContainText('合計 20 TMU')
  await expect(page.getByTestId('draft-row')).toHaveCount(5)

  // 單列的組：原話在列下方；人工新增標沒有原話
  const single = page.getByTestId('draft-row').filter({ hasText: '蓋上上蓋' })
  await expect(single.getByTestId('work-row-source')).toContainText('原話：Top cover')
  await expect(single.getByTestId('work-row-rowno')).toHaveText('Excel 第 24 列')
  await expect(page.getByTestId('draft-row').filter({ hasText: '手動加的動作' }).getByTestId('work-row-source'))
    .toHaveText('（人工新增，沒有原話）')

  // 收起／展開
  await scan.getByTestId('work-group-toggle').click()
  await expect(scan.getByTestId('draft-row')).toHaveCount(0)
  await expect(scan.getByTestId('work-group-head')).toBeVisible()
  await expect(scan.getByTestId('work-group-pending')).toHaveText('1 列待處理')  // 收起後仍看得到有待處理的列
  await expect(written.getByTestId('work-group-pending')).toHaveCount(0)
  await scan.getByTestId('work-group-toggle').click()
  await expect(scan.getByTestId('draft-row')).toHaveCount(3)
  await page.getByTestId('work-collapse-all').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(2)  // 只剩單列的草稿
  await expect(page.getByTestId('work-row')).toHaveCount(0)
  await page.getByTestId('work-expand-all').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(5)

  // 勾整組草稿：批量作用到三列；已寫入的組沒有勾選框
  await expect(written.getByTestId('work-group-pick')).toHaveCount(0)
  await scan.getByTestId('work-group-pick').check()
  await expect(scan.getByTestId('work-pick').first()).toBeChecked()
  await expect(page.getByTestId('work-batch-delete')).toBeEnabled()
  await expect(page.getByText('已選 3 個')).toBeVisible()
  await scan.getByTestId('work-group-pick').uncheck()
  await expect(page.getByText('已選 0 個')).toBeVisible()

  // 篩選：組內只有一列有待處理的問題 → 組標題還在，只列看得到的那一列
  await page.getByTestId('work-filter-todo').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(1)
  await expect(page.getByTestId('work-group-head')).toHaveCount(0)  // 只剩一列：改成列下方小字
  await expect(page.getByTestId('draft-row').getByTestId('work-row-source')).toContainText('原話：Scan Sled SN*6')
})

test('組收起後按「確認全部」被擋下：有被擋下列的組強制展開，組頭顯示待處理徽章', async ({ page }) => {
  const fake = new FakeDrafts()
  const src = { source_text: 'Scan Sled SN*6', source_row_no: 3 }
  const a = fake.add({ cycle: GM, narrative: '拿起掃描槍' }, { group_key: 'g-scan', source: 'rule_based', ...src })
  fake.add({ cycle: GM, narrative: '掃描序號' }, { group_key: 'g-scan', source: 'rule_based', ...src })
  fake.extraIssues[a.id] = [{ code: 'distance_missing', severity: 'block', field: 'a0', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  const grp = page.locator('[data-testid="work-group"][data-group-key="g-scan"]')
  await grp.getByTestId('work-group-toggle').click()
  await expect(grp.getByTestId('draft-row')).toHaveCount(0)
  await expect(grp.getByTestId('work-group-pending')).toHaveText('1 列待處理')
  await page.getByTestId('draft-confirm-all').click()
  await expect(page.getByTestId('draft-msg')).toBeVisible()
  await page.getByTestId('work-filter-all').click()
  await expect(grp.getByTestId('draft-row')).toHaveCount(2)  // 被擋下的列所在的組強制展開
  await expect(grp.getByTestId('work-group-pending')).toHaveText('1 列待處理')
})

test('組標題「N 列待處理」徽章顏色：只有 AI 提示＝琥珀，有被擋下的列＝紅；數字都算', async ({ page }) => {
  const fake = new FakeDrafts()
  const hint = { complete: true, issues: ['ai_candidate_preview', 'ai_possible_duplicate'] }
  const add = (group: string, narrative: string, extra: Partial<Draft> = {}) =>
    fake.add({ cycle: GM, narrative }, { group_key: group, source: 'ai_service', source_text: `原句 ${group}`, ...extra })
  add('g-hint', '甲一', { parse_snapshot: hint })
  add('g-hint', '甲二')
  add('g-block', '乙一', { parse_snapshot: hint })
  const blocked = add('g-block', '乙二')
  add('g-stale', '丙一', { stale_reason: 'rule_set_changed' })
  add('g-stale', '丙二')
  fake.extraIssues[blocked.id] = [{ code: 'distance_missing', severity: 'block', field: 'a0', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  const badge = (g: string) => page.locator(`[data-testid="work-group"][data-group-key="${g}"]`).getByTestId('work-group-pending')
  await expect(badge('g-hint')).toHaveText('1 列待處理')
  await expect(badge('g-hint')).toHaveClass(/bg-amber-50/)
  await expect(badge('g-hint')).not.toHaveClass(/bg-red-50/)
  await expect(badge('g-block')).toHaveText('2 列待處理')
  await expect(badge('g-stale')).toHaveText('1 列待處理')  // 被退回的草稿也算被擋下
  for (const g of ['g-block', 'g-stale']) {
    await expect(badge(g)).toHaveClass(/bg-red-50/)
    await expect(badge(g)).not.toHaveClass(/bg-amber-50/)
  }
})

test('篩掉組內部分列時，組標題仍顯示並只算看得到的列', async ({ page }) => {
  const fake = new FakeDrafts()
  const src = { source_text: 'Tighten Plastic cover screws x 6', source_row_no: 20 }
  const rows = [1, 2, 3].map(n => fake.add({ cycle: GM, narrative: `鎖第${n}顆` }, { group_key: 'g-t', source: 'rule_based', ...src }))
  fake.extraIssues[rows[0].id] = [{ code: 'distance_missing', severity: 'block', field: 'a0', detail: {} }]
  fake.extraIssues[rows[1].id] = [{ code: 'distance_missing', severity: 'block', field: 'a0', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('work-filter-todo').click()
  await expect(page.getByTestId('draft-row')).toHaveCount(2)
  await expect(page.getByTestId('work-group-source')).toHaveText('原話：Tighten Plastic cover screws x 6')
  await expect(page.getByTestId('work-group-count')).toHaveText('2 個動作')
})

test('抽屜最上方唯讀顯示原話與列號（草稿與已寫入的列）；人工新增沒有這一塊', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.add({ cycle: GM, narrative: '拿起掃描槍' }, { group_key: 'g-scan', source: 'rule_based', source_text: 'Scan Sled SN*6', source_row_no: 3 })
  fake.add({ cycle: GM, narrative: '手動加的動作' })
  fake.rows.push(writtenRow('w1', 1, '已寫甲', { source_text: 'Pick up Rear Backplane', source_group_key: 'g-w', source_row_no: 41 }))
  await install(page, fake)
  await enterWorkspace(page)

  await page.getByTestId('draft-row').filter({ hasText: '拿起掃描槍' }).getByTestId('draft-edit').click()
  await expect(page.getByTestId('drawer-source-text')).toHaveText('Scan Sled SN*6')
  await expect(page.getByTestId('drawer-source-rowno')).toHaveText('Excel 第 3 列')
  await expect(page.getByTestId('drawer-source').locator('input, textarea')).toHaveCount(0)  // 唯讀
  await page.getByTestId('row-drawer-close').click()

  await page.getByTestId('draft-row').filter({ hasText: '手動加的動作' }).getByTestId('draft-edit').click()
  await expect(page.getByTestId('row-drawer')).toBeVisible()
  await expect(page.getByTestId('drawer-source')).toHaveCount(0)
  await page.getByTestId('row-drawer-close').click()

  await page.getByTestId('work-row').getByTestId('work-edit').click()
  await expect(page.getByTestId('drawer-source-text')).toHaveText('Pick up Rear Backplane')
  await expect(page.getByTestId('drawer-source-rowno')).toHaveText('Excel 第 41 列')
})

async function openImport(page: Page, fake: FakeDrafts) {
  await install(page, fake)
  await enterWorkspace(page)
  await toInput(page)
  await page.getByTestId('input-mode-upload').click()
  await page.getByTestId('upload-open').click()
  await page.setInputFiles('input[type=file]',
    { name: 'g.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('x') })
}
const FIELD_ALL = ['description', 'part_no', 'hand', 'seconds', 'quantity', 'element_class', 'notes', 'wi_group']
const colSel = (page: Page, label: string) => page.locator('label', { hasText: label }).locator('select')

test('匯入欄位自動辨識：Operation／Time(s)／Qty 自動對應並標「請確認」，改動後標記消失', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.uploadFields = FIELD_ALL
  fake.uploadGrid = [['Operation', 'Time(s)', 'Qty', '備註說明'], ['拿起螺絲', 1.2, 2, 'x']]
  await openImport(page, fake)
  await expect(colSel(page, '描述（必）')).toHaveValue('0')
  await expect(colSel(page, '秒（工時）')).toHaveValue('1')
  await expect(colSel(page, '次數')).toHaveValue('2')
  for (const f of ['description', 'seconds', 'quantity']) await expect(page.getByTestId(`auto-guess-${f}`)).toContainText('自動辨識，請確認')
  await expect(page.getByTestId('auto-guess-time_unit')).toBeVisible()  // Time(s) → 秒
  await expect(page.getByTestId('auto-guess-hand')).toHaveCount(0)
  await expect(page.getByTestId('quantity-missing-hint')).toHaveCount(0)

  // 使用者改動：該欄標記消失，其他欄仍在
  await colSel(page, '次數').selectOption('3')
  await expect(page.getByTestId('auto-guess-quantity')).toHaveCount(0)
  await expect(page.getByTestId('auto-guess-seconds')).toBeVisible()
  // 改成不指定數量 → 顯示提示（不阻擋預覽）
  await colSel(page, '次數').selectOption('-1')
  await expect(page.getByTestId('quantity-missing-hint')).toContainText('所有列的「這一句做幾次」都會是 1')
  await page.getByRole('button', { name: '預覽' }).click()
  await expect(page.getByTestId('import-drafts-confirm')).toBeVisible()
  expect(fake.mapBody).toMatchObject({ column_map: { description: 0, seconds: 1 }, time_unit: 'sec' })
})

test('匯入欄位自動辨識：套用匯入設定檔以設定檔為準，不被自動辨識覆蓋', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.uploadFields = FIELD_ALL
  fake.uploadGrid = [['Operation', 'Time(s)', 'Qty', 'Other'], ['拿起螺絲', 1.2, 2, 'x']]
  fake.uploadProfiles = [{ id: 'p1', name: '我的設定檔', sheet_hint: 'S1', header_row: 0,
    column_map: { description: 3, seconds: 1 }, time_unit: 'min', owner: null }]
  await openImport(page, fake)
  await expect(page.getByTestId('auto-guess-quantity')).toBeVisible()
  await page.locator('label', { hasText: '套用範本' }).locator('select').selectOption('p1')
  await expect(colSel(page, '描述（必）')).toHaveValue('3')
  await expect(colSel(page, '秒（工時）')).toHaveValue('1')
  await expect(colSel(page, '次數')).toHaveValue('-1')  // 設定檔沒指定 → 清空，不保留自動猜的
  await expect(page.locator('[data-testid^="auto-guess-"]')).toHaveCount(0)
  await expect(page.locator('label', { hasText: '工時單位' }).locator('select')).toHaveValue('min')
})

// ── 已寫入列的抽屜：沒動格位就原封保留（ADR-049 追記 2026-12-31 審查修正）──

/** 後端 CycleIn 完整 dump 的形狀（每格都帶 repeat_count／manual_override 預設鍵）。 */
const slot = (x: Record<string, unknown> = {}) => ({ ...x, repeat_count: null, manual_override: null })
const A0 = slot({ reach_cm: 0, twist_deg: 0, foot_cm: 0 })
const M1 = (cm: number) => ({ verb_code: 'm_push', distance_cm: cm, angle_deg: 0, revolutions: 1, diameter_cm: 0 })
const CM_FULL = {
  seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2',
  a0: { ...A0, reach_cm: 5 }, b1: slot({ b_code: null }), g2: slot({ g_code: 'g_simple', modifiers: {} }),
  a3: null, b4: null, p5: null,
  m3: { ...slot({ m_components: [M1(12), M1(30)] }), repeat_count: 3 },
  x4: slot({ x_code: 'x_none', x_seconds: 0 }), i5: slot({ i_code: 'i_none' }), a6: A0,
  frequency: 1, simo_group_id: null,
}
const NARR_CM = '右手推治具兩段'
const cmRow = (over: Record<string, unknown> = {}) => writtenRow('w1', 1, NARR_CM, {
  wi_group: '上料', to_vocab_id: 'v-place', distance_status: 'confirmed',
  cycle: { seq_kind: 'CM', total_tmu: 48, total_seconds: 1.728, narrative: NARR_CM, narrative_en: null,
    slot_inputs: CM_FULL, rule_set_id: 'rs-1', breakdown: [] }, ...over })
/** CM（被測的列）的試算改成由測試決定何時回、回多少；其他編輯器（預設 GM）的照常立刻回。 */
async function controlCalc(page: Page) {
  const held: Array<(tmu: number) => Promise<void>> = []
  await page.route('**/api/v2/minimost/calculate', route => {
    if ((route.request().postDataJSON() as { seq: string }).seq !== 'CM') return route.fallback()
    held.push(tmu => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seq: 'CM',
      rule_set_code: 'MINIMOST_FACTORY_V2', total_tmu: tmu, total_seconds: tmu * 0.036, tech_line: 'x', breakdown: [] }) }))
  })
  return held
}
async function saveSheet(page: Page, fake: FakeDrafts) {
  await page.getByTestId('row-drawer-close').click()
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect.poll(() => fake.saves.length).toBe(1)
  return (fake.saves[0].rows as Array<Record<string, unknown>>)[0]
}

test('已寫入的列只改作業名稱：格位（兩個 M 分量＋M 重複 3 次）、TMU、敘述、距離狀態都原封不動', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(cmRow())
  await install(page, fake)
  const held = await controlCalc(page)
  await enterWorkspace(page)
  const row = page.getByTestId('work-row').first()
  await expect(row).toContainText('48 TMU')
  await row.getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect.poll(() => held.length).toBe(1)
  await held[0](7)  // 編輯器放不下全部內容，試算出來是簡化後的值：不得寫回這一列
  await expect(drawer).toContainText('7')
  await drawer.getByTestId('drawer-wi-group').fill('上料與檢查')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  await expect.soft(row).toContainText('48 TMU')
  const sent = await saveSheet(page, fake)
  expect.soft(sent.wi_group).toBe('上料與檢查')
  expect.soft(sent.cycle).toEqual(CM_FULL)
  expect.soft(sent.narrative).toBe(NARR_CM)
  expect.soft('distance_status' in sent).toBe(false)
})

test('已寫入的列改頻率：格位與每次 TMU 原封不動，敘述交給後端重建', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(cmRow())
  await install(page, fake)
  const held = await controlCalc(page)
  await enterWorkspace(page)
  const row = page.getByTestId('work-row').first()
  await row.getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect.poll(() => held.length).toBe(1)
  await held[0](7)
  await drawer.getByTestId('summary-freq').fill('3')
  await drawer.getByTestId('drawer-apply').click()
  await expect.soft(row).toContainText('48 TMU')
  const sent = await saveSheet(page, fake)
  expect(sent).toMatchObject({ frequency: 3, cycle: CM_FULL, narrative: null })
})

test('已寫入的列改格位：這次的試算回來前不能套用（上一次的試算晚到也不算），回來後送出新格位', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(cmRow())
  await install(page, fake)
  const held = await controlCalc(page)
  await enterWorkspace(page)
  const row = page.getByTestId('work-row').first()
  await row.getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect.soft(drawer.getByTestId('drawer-simplify')).toBeVisible()
  await expect.poll(() => held.length).toBe(1)  // 載入時的試算還沒回
  await drawer.getByTestId('flow-item-G').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await modal.locator('select').first().selectOption('g_pick_collect')
  await held[0](7)  // 舊格位的試算這時才到
  await modal.getByRole('button', { name: '✕' }).click()
  await expect.poll(() => held.length).toBe(2)
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await held[1](21)
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await drawer.getByTestId('drawer-apply').click()
  await expect(row).toContainText('21 TMU')
  const sent = await saveSheet(page, fake)
  expect(sent).toMatchObject({ narrative: null, cycle: { seq: 'CM', g2: { g_code: 'g_pick_collect' }, m3: { m_components: [M1(12)] } } })
})

test('數量未預填的說明：人改過次數（含按採用）就不再顯示；次數還是 1、或只按略過都保留', async ({ page }) => {
  const fake = new FakeDrafts()
  const quantity = { excel: 4, rule: '5', applied: false, reason: 'object_count_not_frequency' }
  const object_count = { n: 4, evidence: '一次拿 4 個' }
  fake.add({ cycle: GM, narrative: '甲' }, { source: 'imported', parse_snapshot: { complete: true, quantity, object_count } } as never)
  fake.add({ cycle: GM, narrative: '乙' }, { source: 'imported', parse_snapshot: { complete: true, quantity, object_count } } as never)
  await install(page, fake)
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  await expect(rows.nth(0).getByTestId('draft-quantity')).toContainText('未預填')
  await rows.nth(1).getByTestId('object-count-skip').click()
  await expect(rows.nth(1).getByTestId('draft-object-count')).toHaveCount(0)
  await expect(rows.nth(1).getByTestId('draft-quantity')).toBeVisible()
  await rows.nth(0).getByTestId('object-count-adopt').click()
  await expect(rows.nth(0).getByTestId('draft-object-count')).toHaveCount(0)
  await expect(rows.nth(0).getByTestId('draft-quantity')).toHaveCount(0)
})

test('採用「這一句做 N 次」：按之前說明會改哪幾列、哪些不改；按之後說明改了哪些、沒改的原因（Howard 2026-12-31 裁決）', async ({ page }) => {
  const fake = new FakeDrafts()
  const FIX = { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', x4: { x_code: 'x_screw_fix', x_seconds: 0 } }
  const src = { source: 'ai_service', group_key: 'g8', source_text: '拿起子，一次拿 8 顆螺絲到機殼鎖附', source_row_no: 5 }
  const snap = { complete: true, issues: [] }
  fake.rows.push(writtenRow('w1', 1, '已寫甲'))
  const add = (narrative: string, cycle: unknown, extra: Record<string, unknown> = {}) =>
    fake.add({ cycle, narrative, frequency: 1 } as never, { ...src, parse_snapshot: { ...snap, ...extra } } as never)
  const driver = add('從工具台拿起螺絲起子', GM)
  const pick = add('從料盒拿起螺絲', GM, { object_count: { n: 8, evidence: '一次拿 8 顆' } })
  const place = add('把螺絲放到機殼', GM)
  const fix = add('鎖附螺絲於機殼', FIX)
  const other = add('按壓上蓋', GM)
  fake.extraIssues[fix.id] = [{ code: 'object_count', severity: 'hint', field: 'cycle',
    detail: countNote({ n: 8, advice: 'repeat', screw_fix: true, evidence: ['一次拿 8 顆'] }) }]
  fake.events[place.id] = [{ stage: 'human_edit', outcome: 'done', actor: 'IEC141289', occurred_at: '2026-12-31T10:00:00Z',
    detail: { fields: ['frequency'], adopted_from: pick.id }, changes: { frequency: [1, 8] } }]
  fake.countPlans[pick.id] = { n: 8, changed: [pick.id, place.id], kept: [
    { row_id: driver.id, reason: 'tool' }, { row_id: fix.id, reason: 'screw_fix' }, { row_id: other.id, reason: 'unknown_object' }] }
  await page.setViewportSize({ width: 1280, height: 1000 })
  await install(page, fake)
  await enterWorkspace(page)
  const row = page.getByTestId('draft-row').filter({ hasText: '從料盒拿起螺絲' })
  await expect(row.getByTestId('object-count-adopt')).toHaveText('採用：這一句做 8 次（共 2 列）')
  await expect(row.getByTestId('object-count-plan')).toContainText('按「採用」會改 2 列（第 3、4 列），都改成做 8 次。')
  const keep = '第 2 列（拿的是工具，不跟著改）；第 5 列（鎖附，次數要另外確認）；第 6 列（認不出是不是同一個物件，請自行檢查）。'
  await expect(row.getByTestId('object-count-keep')).toHaveText(`同一句的其他列不會改：${keep}`)
  await page.screenshot({ path: test.info().outputPath('adopt-before.png'), fullPage: true })

  // 其中一列正在抽屜編輯：先擋，不送出
  await page.getByTestId('draft-row').filter({ hasText: '把螺絲放到機殼' }).getByTestId('draft-edit').click()
  await expect(page.getByTestId('row-drawer')).toBeVisible()
  await row.getByTestId('object-count-adopt').dispatchEvent('click')
  await expect(page.getByTestId('draft-msg')).toContainText('第 4 列正在編輯')
  expect(fake.adoptCalls).toEqual([])
  await page.getByTestId('row-drawer-close').click()

  await row.getByTestId('object-count-adopt').click()
  await expect(page.getByTestId('draft-msg')).toHaveText(`已改 2 列（第 3、4 列），都改成做 8 次。 同一句的其他列沒有改：${keep}`)
  expect(fake.adoptCalls).toEqual([{ id: pick.id, expected: [pick.id, place.id] }])
  expect(fake.patches).toEqual([])  // 不再由前端逐列改
  await expect(row.getByTestId('draft-object-count')).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('adopt-after.png'), fullPage: true })
  // 採用後鎖附列一直提醒，直到次數對了或按略過；不擋確認
  const fixRow = page.getByTestId('draft-row').filter({ hasText: '鎖附螺絲於機殼' })
  await expect(fixRow.getByTestId('draft-object-count')).toContainText(
    '句子寫「一次拿 8 顆」。連續鎖 8 顆時只乘鎖附這個動作：請按「編輯」，把 X「同一次拿住，動作重複幾次」設成 8（目前 1），「這一句做幾次」設成 1（目前 1）。')
  await expect(fixRow.getByTestId('work-issue-object_count')).toHaveText('次數請確認')
  await expect(page.getByTestId('draft-counts')).toContainText('待處理 1')
  await expect(page.getByTestId('work-filter-review')).toContainText('(1)')
  await enterWorkspace(page)  // 重新整理後訊息已不在，提醒還在
  await expect(page.getByTestId('draft-msg')).toHaveCount(0)
  await expect(fixRow.getByTestId('draft-object-count')).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('fix-reminder.png'), fullPage: true })
  // 跟著改的列：處理紀錄說明是跟著別列一起改的
  await page.getByTestId('draft-row').filter({ hasText: '把螺絲放到機殼' }).getByTestId('draft-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('第 4 列（草稿）')  // 與表上、訊息裡的列號相同
  await expect(drawer.getByTestId('drawer-source-rowno')).toHaveText('Excel 第 5 列')
  await drawer.getByTestId('row-drawer-tab-history').click()
  await expect(drawer.getByTestId('row-history-adopted')).toHaveText('同一句另一列採用建議時一起改')
  await page.getByTestId('row-drawer-close').click()
  await fixRow.getByTestId('object-count-skip').click()
  await expect.poll(() => fake.dismissCalls).toEqual([{ id: fix.id, code: 'object_count' }])
})

test('採用「這一句做 N 次」：後端說列剛有變動（409）時顯示失敗、提示還在；不能採用時說明原因、沒有「採用」鈕', async ({ page }) => {
  const fake = new FakeDrafts()
  const snap = { source: 'ai_service', parse_snapshot: { complete: true, issues: [], object_count: { n: 4, evidence: '一次拿 4 個' } } } as never
  const a = fake.add({ cycle: GM, narrative: '甲', frequency: 1 }, snap)
  const plain = { source: 'ai_service', parse_snapshot: { complete: true, issues: [] } } as never
  const blocked = (narrative: string, frequency: number, reason: string, over: Record<string, unknown> = {}) => {
    const d = fake.add({ cycle: GM, narrative, frequency }, plain)
    fake.extraIssues[d.id] = [{ code: 'object_count', severity: 'hint', field: null, detail: countNote({ reason, frequency, ...over }) }]
  }
  blocked('乙', 1, 'sentence', { evidence: ['一次拿 4 個', '共 8 個'] })
  blocked('丙', 2.3000000000000003, 'excel_differs')
  blocked('丁', 1, 'sentence', { screw_fix: true, evidence: [] })
  await install(page, fake)
  await page.route(`**/rows/${a.id}/adopt-object-count`, route => route.fulfill({ status: 409, contentType: 'application/json',
    body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) }))
  await enterWorkspace(page)
  const rows = page.getByTestId('draft-row')
  // 不能採用時：第一行只說現況與請確認，不建議一個數字；原因另起一行
  const note = (i: number) => rows.nth(i).getByTestId('draft-object-count')
  await expect(note(1)).toContainText('句子寫「一次拿 4 個、共 8 個」')
  await expect(note(1)).toContainText('目前「這一句做幾次」是 1，請確認')
  await expect(note(1)).not.toContainText('設成')
  await expect(rows.nth(1).getByTestId('object-count-no-adopt')).toHaveText(zhTW.workbench.drafts.countBlocked.sentence)
  await expect(rows.nth(1).getByTestId('work-issue-object_count')).toHaveAttribute('title', /次數可能不對/)
  await expect(note(2)).toContainText('目前「這一句做幾次」是 2.3，')  // 不顯示浮點誤差
  await expect(rows.nth(2).getByTestId('object-count-no-adopt')).toHaveText(zhTW.workbench.drafts.countBlocked.excel_differs)
  await expect(note(3)).toContainText('Excel 的數量還沒有算進鎖附')
  await expect(rows.nth(1).getByTestId('object-count-adopt')).toHaveCount(0)
  await expect(rows.nth(1).getByTestId('object-count-skip')).toBeVisible()
  await rows.nth(0).getByTestId('object-count-adopt').click()
  await expect(page.getByTestId('draft-msg')).toContainText('沒有採用，一列都沒改')
  await expect(rows.nth(0).getByTestId('draft-object-count')).toBeVisible()
  await page.route(`**/rows/${a.id}/dismiss-hint`, route => route.fulfill({ status: 409, contentType: 'application/json',
    body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) }))
  await rows.nth(0).getByTestId('object-count-skip').click()
  await expect(page.getByTestId('draft-msg')).toHaveText(zhTW.workbench.drafts.hintGone)
})

// ── 抽屜開著不關、連續改（ADR-049 追記 2027-01-01 審查修正）──

const ONE_M = { ...CM_FULL, m3: slot({ m_components: [M1(12)] }) }
const oneM = (status: string | null) => cmRow({ distance_status: status, cycle: { ...(cmRow().cycle as object), slot_inputs: ONE_M } })
const saveNow = async (page: Page, fake: FakeDrafts, nth: number) => {
  await page.getByRole('button', { name: '儲存', exact: true }).click()
  await expect.poll(() => fake.saves.length).toBe(nth)
  return (fake.saves[nth - 1].rows as Array<Record<string, unknown>>)[0]
}

test('已寫入的列：改 M 距離存檔後距離狀態被退回，抽屜不關再改別欄，不可以把「已確認」送回去', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(oneM('confirmed'))
  await install(page, fake)
  const held = await controlCalc(page)
  await enterWorkspace(page)
  await page.getByTestId('work-row').first().getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('drawer-distance')).toHaveValue('confirmed')
  await expect.poll(() => held.length).toBe(1)
  await held[0](48)
  await drawer.getByTestId('flow-item-M').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await modal.locator('select').nth(1).selectOption('45')
  await modal.getByRole('button', { name: '✕' }).click()
  await expect.poll(() => held.length).toBe(2)
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 上一次的 TMU（48）不能拿來套用
  await held[1](60)
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => held.length).toBe(3)  // 只改距離：套用時用這一列原本的內容（只換距離）再算一次
  await held[2](60)
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  const first = await saveNow(page, fake, 1)
  expect(first).toMatchObject({ cycle: { m3: { m_components: [{ distance_cm: 45 }] } } })
  expect('distance_status' in first).toBe(false)
  expect(fake.rows[0].distance_status).toBeNull()
  await expect(drawer.getByTestId('drawer-distance')).toHaveValue('')  // 抽屜跟著顯示未標示
  await drawer.getByTestId('drawer-wi-group').fill('換個名稱')
  await drawer.getByTestId('drawer-apply').click()
  const second = await saveNow(page, fake, 2)
  expect(second.wi_group).toBe('換個名稱')
  expect('distance_status' in second).toBe(false)
  expect(fake.rows[0].distance_status).toBeNull()
})

test('已寫入的列：抽屜開著時在距離表標「手動」，抽屜跟著變；之後改別欄不會把它改掉。自己選的狀態照樣送出', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(oneM(null))
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId('work-row').first().getByTestId('work-edit').click()
  const drawer = page.getByTestId('row-drawer')
  await expect(drawer.getByTestId('drawer-distance')).toHaveValue('')
  await openSection(page, 'distance')
  await page.getByTestId('distance-toggle').click()
  await page.getByTestId('distance-mark-manual').first().click()
  await expect(drawer.getByTestId('drawer-distance')).toHaveValue('manual')
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 不是在抽屜裡改的，不算未套用的修改
  await drawer.getByTestId('drawer-wi-group').fill('換個名稱')
  await drawer.getByTestId('drawer-apply').click()
  expect(await saveNow(page, fake, 1)).toMatchObject({ wi_group: '換個名稱', distance_status: 'manual' })
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await drawer.getByTestId('drawer-apply').click()
  expect(await saveNow(page, fake, 2)).toMatchObject({ distance_status: 'not_applicable' })
  await drawer.getByTestId('drawer-wi-group').fill('再換')
  await drawer.getByTestId('drawer-apply').click()
  expect('distance_status' in (await saveNow(page, fake, 3))).toBe(false)  // 送過一次就不再送
})

test('草稿抽屜：重讀還沒回來時連續套用，不可以把剛改的次數改回去；沒動格位隨時可以再套用；採用後馬上開抽屜也是新次數', async ({ page }) => {
  const fake = new FakeDrafts()
  const snap = { source: 'ai_service', group_key: 'g1', parse_snapshot: { complete: true, issues: [], object_count: { n: 4, evidence: '一次拿 4 個' } } } as never
  fake.add({ cycle: GM, narrative: '甲', frequency: 1 })
  const b = fake.add({ cycle: GM, narrative: '乙', frequency: 1 }, snap)
  await install(page, fake)
  await enterWorkspace(page)
  let release = () => {}
  const gate = new Promise<void>(res => { release = res })
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, async route => {
    if (route.request().method() === 'GET') await gate
    return route.fallback()
  })
  await page.getByTestId('draft-edit').first().click()
  const drawer = page.getByTestId('row-drawer')
  await drawer.getByTestId('summary-freq').fill('3')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  await expect(drawer.getByTestId('summary-freq')).toHaveValue('3')
  await drawer.getByTestId('drawer-wi-group').fill('換個名稱')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(2)
  expect(fake.patches[1]).toMatchObject({ content: { frequency: 3, wi_group: '換個名稱' } })
  await page.getByTestId('row-drawer-close').click()
  await page.getByTestId('object-count-adopt').click()
  await expect(page.getByTestId('draft-msg')).toContainText('都改成做 4 次')
  await page.getByTestId('draft-edit').nth(1).click()
  await expect(drawer.getByTestId('summary-freq')).toHaveValue('4')
  release()
  await expect(drawer.getByTestId('summary-freq')).toHaveValue('4')
  expect(b.content.frequency).toBe(4)
})

// ── 抽屜只送使用者改過的欄位（2027-01-01 複查：舊的「已確認」被送回、重算後用舊內容覆蓋）──
const drawerOf = (p: Page) => p.getByTestId('row-drawer')
async function openDrawer(page: Page, fake: FakeDrafts, edit: 'work-edit' | 'draft-edit') {
  await install(page, fake)
  await enterWorkspace(page)
  await page.getByTestId(edit).first().click()
  await expect(drawerOf(page).getByTestId('drawer-distance')).toBeVisible()
}
async function pickM(page: Page, cm: string) {
  await drawerOf(page).getByTestId('flow-item-M').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await modal.locator('select').nth(1).selectOption(cm)
  await modal.getByRole('button', { name: '✕' }).click()
}
const oneDraft = (fake: FakeDrafts, status: string | null) =>
  fake.add({ cycle: ONE_M, narrative: '推', to_vocab_id: 'v', frequency: 1, distance_status: status })
/** 步驟 3 的重算：把第一列改成 status、a6=5、M=mCm；回應前先等 gate。 */
async function onCompute(page: Page, fake: FakeDrafts, status: string | null, mCm = 12, gate: Promise<void> = Promise.resolve()) {
  await page.route('**/drafts/compute-distances', async route => {
    await gate
    const d = fake.drafts[0]
    d.content = { ...d.content, distance_status: status, cycle: { ...ONE_M, a6: { ...A0, reach_cm: 5 }, m3: slot({ m_components: [M1(mCm)] }) } }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ worksheet_id: WS,
      rows: [{ draft_id: d.id, status: 'computed', distance_status: status, slots: [], b: [] }] }) })
  })
}
// 抽屜蓋在步驟列上；重算可能來自別的分頁或背景，所以直接觸發
async function recompute(page: Page) {
  await page.getByTestId('ws-step-3').dispatchEvent('click')
  await page.getByTestId('compute-run').dispatchEvent('click')
}
type Sent = { distance_status: string | null; frequency: number; wi_group: string | null
  cycle: { a6: { reach_cm: number }; m3: { m_components: Array<{ distance_cm: number }> } } }
const sent = (fake: FakeDrafts, i = 0) => (fake.patches[i] as { content: Sent }).content

for (const when of ['套用前', '套用後、存檔前']) {
  test(`已寫入的列：距離狀態切走再切回「已確認」（${when}）＝沒改，不送回去`, async ({ page }) => {
    const fake = new FakeDrafts()
    fake.rows.push(oneM('confirmed'))
    await openDrawer(page, fake, 'work-edit')
    const drawer = drawerOf(page)
    const toggle = async () => {
      await drawer.getByTestId('drawer-distance').selectOption('manual')
      await drawer.getByTestId('drawer-distance').selectOption('confirmed')
    }
    if (when === '套用前') { await toggle(); await expect(drawer.getByTestId('drawer-apply')).toBeDisabled() }
    await pickM(page, '30')
    await drawer.getByTestId('drawer-apply').click()
    if (when !== '套用前') { await toggle(); await expect(drawer.getByTestId('drawer-apply')).toBeDisabled() }
    expect('distance_status' in (await saveNow(page, fake, 1))).toBe(false)
    await expect(drawer.getByTestId('drawer-distance')).toHaveValue('')
    await expect(drawer.getByTestId('drawer-distance').locator('option[value=confirmed]')).toHaveCount(0)  // 不能再標回已確認
    await drawer.getByTestId('summary-freq').fill('3')
    await drawer.getByTestId('drawer-apply').click()
    expect('distance_status' in (await saveNow(page, fake, 2))).toBe(false)
    expect(fake.rows[0].distance_status).toBeNull()
  })
}

test('已寫入的列：改了距離狀態沒套用就換列，下一列不會帶著上一列的選擇', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(oneM(null), { ...oneM(null), wi_row_id: 'w2', seq_no: 2 })
  await openDrawer(page, fake, 'work-edit')
  const drawer = drawerOf(page)
  await drawer.getByTestId('drawer-distance').selectOption('manual')
  page.once('dialog', d => void d.accept())
  await drawer.getByRole('button', { name: '下一列' }).click()
  await expect(drawer.getByTestId('row-drawer-title')).toContainText('第 2 列')
  await expect(drawer.getByTestId('drawer-distance')).toHaveValue('')
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
})

for (const [from, to] of [[null, 'confirmed'], ['confirmed', null]] as const) {
  test(`草稿抽屜：有未套用的修改時重算（${from}→${to}），正在改的保留、沒改的用重算後的值`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, from)
    await openDrawer(page, fake, 'draft-edit')
    await onCompute(page, fake, to, 45)
    const drawer = drawerOf(page)
    await drawer.getByTestId('drawer-wi-group').fill('換名稱')
    await recompute(page)
    await expect(drawer.getByTestId('drawer-distance')).toHaveValue(to ?? '')
    await expect(drawer.getByTestId('drawer-wi-group')).toHaveValue('換名稱')
    await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
    await drawer.getByTestId('drawer-apply').click()
    await expect.poll(() => fake.patches.length).toBe(1)
    expect(sent(fake)).toMatchObject({ wi_group: '換名稱', distance_status: to, cycle: { a6: { reach_cm: 5 }, m3: { m_components: [{ distance_cm: 45 }] } } })
  })
}

test('草稿抽屜：沒有未套用的修改時重算，欄位直接換成新值', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, 'confirmed')
  await openDrawer(page, fake, 'draft-edit')
  await onCompute(page, fake, null)
  await recompute(page)
  await expect(drawerOf(page).getByTestId('drawer-distance')).toHaveValue('')
  await expect(drawerOf(page).getByTestId('drawer-apply')).toBeDisabled()
})

for (const useNew of [true, false]) {
  test(`草稿抽屜：正在改的格位被重算改掉時先問，選「${useNew ? '用更新後的值' : '用我改的'}」才能套用`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, null)
    await openDrawer(page, fake, 'draft-edit')
    await onCompute(page, fake, 'confirmed', 45)
    const drawer = drawerOf(page)
    await pickM(page, '30')
    await drawer.getByTestId('summary-freq').fill('3')
    await recompute(page)
    await expect(drawer.getByTestId('drawer-conflict')).toContainText('「格位」')
    await expect(drawer.getByTestId('drawer-waiting')).toHaveCount(0)
    await page.waitForTimeout(800)  // 重算完了、試算也回來了：這時還不能套用只因為衝突
    await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    await drawer.getByTestId(useNew ? 'drawer-conflict-new' : 'drawer-conflict-mine').click()
    await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
    await drawer.getByTestId('drawer-apply').click()
    await expect.poll(() => fake.patches.length).toBe(1)
    expect(sent(fake)).toMatchObject({ frequency: 3, cycle: { a6: { reach_cm: 5 }, m3: { m_components: [{ distance_cm: useNew ? 45 : 30 }] } } })
  })
}

test('草稿抽屜：重算到清單重讀完成前不能套用，之後送出的是新距離', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  let compute = () => {}, reread = () => {}
  const computeGate = new Promise<void>(r => { compute = r }), rereadGate = new Promise<void>(r => { reread = r })
  await openDrawer(page, fake, 'draft-edit')
  await onCompute(page, fake, 'confirmed', 45, computeGate)
  const drawer = drawerOf(page)
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, async route => {
    if (route.request().method() === 'GET') await rereadGate
    return route.fallback()
  })
  const done = page.waitForResponse('**/drafts/compute-distances')
  await recompute(page)
  await drawer.getByTestId('summary-freq').fill('3')
  await expect(drawer.getByTestId('drawer-waiting')).toBeVisible()
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  compute()
  await done
  await page.waitForTimeout(300)
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 算完了但清單還沒重讀回來
  reread()
  await expect(drawer.getByTestId('drawer-waiting')).toHaveCount(0)
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  expect(sent(fake)).toMatchObject({ frequency: 3, distance_status: 'confirmed', cycle: { a6: { reach_cm: 5 }, m3: { m_components: [{ distance_cm: 45 }] } } })
})

test('草稿抽屜：送出期間欄位鎖住，不會丟掉新的輸入；改格位後要等這一次的試算才能套用', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  await install(page, fake)
  const held = await controlCalc(page)
  await enterWorkspace(page)
  await page.getByTestId('draft-edit').first().click()
  const drawer = drawerOf(page)
  await expect.poll(() => held.length).toBe(1)
  await held[0](4848)
  await expect(drawer).toContainText('4848')  // 打開時的試算已經回來
  await pickM(page, '30')
  await expect.poll(() => held.length).toBe(2)
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 上一次的試算不能拿來套用
  await held[1](60)
  let release = () => {}
  const gate = new Promise<void>(r => { release = r })
  await page.route('**/api/v2/worksheet-drafts/*', async route => { await gate; return route.fallback() })
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-wi-group')).toBeDisabled()
  await expect(drawer.getByTestId('summary-freq')).toBeDisabled()
  release()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  await expect(drawer.getByTestId('drawer-wi-group')).toBeEnabled()
})

test('草稿抽屜：衝突的兩邊改成一樣就不再算衝突，之後再改也不會又跳出來', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  await openDrawer(page, fake, 'draft-edit')
  await onCompute(page, fake, 'confirmed', 45)
  const drawer = drawerOf(page)
  await pickM(page, '30')
  await recompute(page)
  await expect(drawer.getByTestId('drawer-conflict')).toBeVisible()
  await pickM(page, '45')
  await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
  await pickM(page, '30')
  await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
})

test('已寫入的列：抽屜裡改的距離狀態，在距離表也被改成別的：先選一個才能套用', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(oneM(null))
  await openDrawer(page, fake, 'work-edit')
  const drawer = drawerOf(page)
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await openSection(page, 'distance')
  await page.getByTestId('distance-toggle').click()
  await page.getByTestId('distance-mark-manual').first().click()
  await expect(drawer.getByTestId('drawer-conflict')).toBeVisible()
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await drawer.getByTestId('drawer-conflict-mine').click()
  await drawer.getByTestId('drawer-apply').click()
  expect(await saveNow(page, fake, 1)).toMatchObject({ distance_status: 'not_applicable' })
})

for (const ok of [true, false]) {
  test(`草稿抽屜：送出途中換到別列，${ok ? '成功' : '失敗'}的結果不可以影響新的那一列`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, null)
    fake.add({ cycle: ONE_M, narrative: '第二列', to_vocab_id: 'v', frequency: 7 })
    await openDrawer(page, fake, 'draft-edit')
    const drawer = drawerOf(page)
    let release = () => {}
    const gate = new Promise<void>(r => { release = r })
    await page.route('**/api/v2/worksheet-drafts/*', async route => {
      await gate
      return ok ? route.fallback() : route.fulfill({ status: 409, contentType: 'application/json',
        body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) })
    })
    await drawer.getByTestId('summary-freq').fill('3')
    await drawer.getByTestId('drawer-apply').click()
    let asked = ''
    page.once('dialog', d => { asked = d.message(); void d.accept() })
    await drawer.getByRole('button', { name: '下一列' }).click()
    await expect(drawer.getByTestId('summary-freq')).toHaveValue('7')
    expect(asked).toBe('這一列的修改正在儲存，離開不會取消；如果沒有存到，會在畫面下方通知。要離開嗎？')
    const done = page.waitForResponse('**/api/v2/worksheet-drafts/*')
    release()
    await done
    await expect(drawer.getByTestId('summary-freq')).toBeEnabled()
    await expect(drawer.getByTestId('summary-freq')).toHaveValue('7')
    await expect(drawer.getByTestId('drawer-msg')).toHaveCount(0)
    const failed = page.getByTestId('ws-apply-failed')
    if (ok) await expect(failed).toHaveCount(0)
    else {  // 失敗要說是哪一列；換步驟也還在，按了才關
      await expect(failed).toContainText(/第 1 列（草稿）剛才的操作沒有完成：.+/)
      await expect(failed).toHaveAttribute('role', 'alert')
      await page.getByTestId('ws-step-3').dispatchEvent('click')
      await expect(failed).toBeVisible()
      await page.getByTestId('ws-apply-failed-close').click()
      await expect(failed).toHaveCount(0)
    }
    await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    await drawer.getByTestId('drawer-wi-group').fill('換名稱')  // 還能繼續改這一列
    await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  })
}

for (const how of ['關閉', '關閉後再打開同一列', '從表上編輯別列', '停在原列'] as const) {
  test(`草稿抽屜：存檔失敗時一定有訊息（${how}）`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, null)
    fake.add({ cycle: ONE_M, narrative: '第二列', to_vocab_id: 'v', frequency: 7 })
    await openDrawer(page, fake, 'draft-edit')
    const drawer = drawerOf(page)
    let release = () => {}
    const gate = new Promise<void>(r => { release = r })
    await page.route('**/api/v2/worksheet-drafts/*', async route => {
      await gate
      return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) })
    })
    await drawer.getByTestId('summary-freq').fill('3')
    await drawer.getByTestId('drawer-apply').click()
    let asked = ''
    page.on('dialog', d => { asked = d.message(); void d.accept() })
    if (how.startsWith('關閉')) {
      await drawer.getByTestId('drawer-cancel').dispatchEvent('click')
      await expect(drawer).toHaveCount(0)
    }
    if (how === '關閉後再打開同一列') await page.getByTestId('draft-edit').first().click()
    if (how === '從表上編輯別列') {
      await page.getByTestId('draft-edit').nth(1).dispatchEvent('click')
      await expect(drawer.getByTestId('summary-freq')).toHaveValue('7')
    }
    release()
    if (how === '停在原列') {
      await expect(drawer.getByTestId('drawer-msg')).toBeVisible()
      await expect(page.getByTestId('ws-apply-failed')).toHaveCount(0)
      await expect(drawer.getByTestId('summary-freq')).toHaveValue('3')  // 沒存到：輸入還在，可以再送
    } else {
      expect(asked).toContain('正在儲存')
      await expect(page.getByTestId('ws-apply-failed')).toContainText('第 1 列（草稿）剛才的操作沒有完成')
      await expect(page.getByTestId('drawer-msg')).toHaveCount(0)
    }
  })
}

for (const how of ['Esc', '取消', '右上角關閉', '下一列', '從表上編輯別列'] as const) for (const ok of [true, false]) {
  test(`草稿抽屜：按「套用」的同一瞬間就離開（${how}），要說正在儲存，不可以說放棄；${ok ? '有存到' : '沒存到會通知'}`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, null)
    fake.add({ cycle: ONE_M, narrative: '第二列', to_vocab_id: 'v', frequency: 7 })
    await openDrawer(page, fake, 'draft-edit')
    const drawer = drawerOf(page)
    let sent = 0
    await page.route('**/api/v2/worksheet-drafts/*', async route => {
      sent++
      return ok ? route.fallback() : route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) })
    })
    await drawer.getByTestId('summary-freq').fill('3')
    await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
    // 同一段程式裡連按：中間畫面來不及更新（真人連按時就是這樣）
    const asked = await page.evaluate(h => {
      const el = (id: string, n = 0) => document.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`)[n]
      const out: string[] = []
      window.confirm = m => { out.push(m ?? ''); return true }
      const apply = el('drawer-apply')
      apply.click()
      apply.click()  // 連點兩下也只送一次
      if (h === 'Esc') window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
      else if (h === '從表上編輯別列') el('draft-edit', 1).click()
      else el({ 取消: 'drawer-cancel', 右上角關閉: 'row-drawer-close', 下一列: 'row-drawer-next' }[h]!).click()
      return out
    }, how)
    expect(asked).toEqual(['這一列的修改正在儲存，離開不會取消；如果沒有存到，會在畫面下方通知。要離開嗎？'])
    if (how.endsWith('列')) await expect(drawer.getByTestId('summary-freq')).toHaveValue('7')
    else await expect(drawer).toHaveCount(0)
    const failed = page.getByTestId('ws-apply-failed')
    if (ok) {
      await expect.poll(() => fake.patches.length).toBe(1)
      expect(fake.patches[0]).toMatchObject({ content: { frequency: 3 } })
      await expect(failed).toHaveCount(0)
    } else await expect(failed).toContainText('第 1 列（草稿）剛才的操作沒有完成')
    expect(sent).toBe(1)
  })
}

/** 送出第 1 列的修改（回應先扣住）；`release()` 之後回 409（`fails` 次；之後照常存）。 */
async function heldApply(page: Page, fails = Infinity, fake = new FakeDrafts()) {
  oneDraft(fake, null)
  for (let i = 2; i <= 30; i++) fake.add({ cycle: ONE_M, narrative: `第 ${i} 列`, to_vocab_id: 'v', frequency: 7 })
  await openDrawer(page, fake, 'draft-edit')
  let release = () => {}
  const gate = new Promise<void>(r => { release = r })
  await page.route('**/api/v2/worksheet-drafts/*', async route => {
    await gate
    if (fails-- <= 0) return route.fallback()
    return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'CONFLICT', message: 'x', detail: { code: 'CONFLICT' } } }) })
  })
  const drawer = drawerOf(page)
  await drawer.getByTestId('summary-freq').fill('3')
  await drawer.getByTestId('drawer-apply').click()
  page.on('dialog', d => void d.accept())
  return { drawer, release }
}
/** 元素中心點最上層的東西是不是它自己（或裡面的東西）：被蓋住就是 false。 */
const onTop = (page: Page, testId: string) => page.getByTestId(testId).evaluate(el => {
  const r = el.getBoundingClientRect()
  return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
})

for (const [width, height] of [[1920, 900], [1100, 800], [390, 800]] as const) {
  test(`離開後存檔失敗的通知：捲動後仍在最上層、按得到，不蓋住抽屜的按鈕（寬 ${width}）`, async ({ page }, info) => {
    const { drawer, release } = await heldApply(page)
    await page.setViewportSize({ width, height })
    await drawer.getByRole('button', { name: '下一列' }).click()
    release()
    await expect(page.getByTestId('ws-apply-failed')).toBeVisible()
    await page.getByTestId('draft-row').last().scrollIntoViewIfNeeded()
    await expect.poll(() => page.evaluate(() => [document.scrollingElement!, ...document.querySelectorAll('main')].some(e => e.scrollTop > 100))).toBe(true)
    await page.screenshot({ path: info.outputPath('apply-failed.png') })
    for (const id of ['ws-apply-failed', 'ws-apply-failed-close', 'drawer-cancel', 'drawer-apply', 'row-drawer-prev', 'row-drawer-next', 'row-drawer-close'])
      expect(await onTop(page, id), id).toBe(true)
    await page.getByTestId('ws-apply-failed-close').click()
    await expect(page.getByTestId('ws-apply-failed')).toHaveCount(0)
  })
}

test('離開整個工時表頁之後才失敗：回到同一份工時表仍看得到', async ({ page }) => {
  const { drawer, release } = await heldApply(page)
  await drawer.getByTestId('drawer-cancel').dispatchEvent('click')
  await page.getByRole('button', { name: '← 返回工時表清單' }).click()
  const done = page.waitForResponse('**/api/v2/worksheet-drafts/*')
  release()
  await done
  await page.getByTestId('case-row-sku').filter({ hasText: '工作區測試' }).click()
  await page.getByRole('button', { name: '編輯工時表' }).click()
  await expect(page.getByTestId('ws-apply-failed')).toContainText('第 1 列（草稿）剛才的操作沒有完成')
})

test('存檔還沒回來時關掉再打開同一列：不能再送一次；回來後才解鎖', async ({ page }) => {
  const { drawer, release } = await heldApply(page)
  await drawer.getByTestId('drawer-cancel').dispatchEvent('click')
  await page.getByTestId('draft-edit').first().click()
  await expect(drawer.getByTestId('summary-freq')).toBeVisible()
  await expect(drawer.getByTestId('summary-freq')).toBeDisabled()
  release()
  await expect(drawer.getByTestId('summary-freq')).toBeEnabled()
})

test('同一列再點一次「編輯」：未套用的修改還在，換到別列時還是會先問', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  fake.add({ cycle: ONE_M, narrative: '第二列', to_vocab_id: 'v', frequency: 7 })
  await openDrawer(page, fake, 'draft-edit')
  const drawer = drawerOf(page)
  await drawer.getByTestId('summary-freq').fill('3')
  let asked = ''
  const sameRow = (d: { message: () => string; dismiss: () => Promise<void> }) => { asked = d.message(); void d.dismiss() }
  page.on('dialog', sameRow)
  await page.getByTestId('draft-edit').first().dispatchEvent('click')
  expect(asked).toBe('')  // 點同一列不必問
  page.off('dialog', sameRow)
  page.once('dialog', d => { asked = d.message(); void d.dismiss() })
  await page.getByTestId('draft-edit').nth(1).dispatchEvent('click')
  expect(asked).toContain('要放棄嗎')
  await expect(drawer.getByTestId('summary-freq')).toHaveValue('3')
})

test('抽屜儲存中關掉：回來之前表上的採用、批次、確認全部都不能按；別列照樣可以改', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.extraIssues.d2 = [{ code: 'object_count', severity: 'hint', field: null, detail: countNote({ n: 4, advice: 'adopt' }) }]
  fake.countPlans.d2 = { n: 4, changed: ['d2'], kept: [] }
  const { drawer, release } = await heldApply(page, 0, fake)
  await drawer.getByTestId('drawer-cancel').dispatchEvent('click')
  await expect(drawer).toHaveCount(0)
  await page.getByTestId('draft-row').nth(2).getByRole('checkbox').check()
  const locked = [page.getByTestId('object-count-adopt'), page.getByTestId('object-count-skip'), page.getByTestId('work-batch-delete')]
  for (const b of [...locked, page.getByTestId('draft-confirm-all')]) await expect(b).toBeDisabled()
  await page.getByTestId('draft-edit').nth(1).click()  // 第 2 列：不受第 1 列影響
  await expect(drawer.getByTestId('summary-freq')).toBeEnabled()
  await drawer.getByTestId('summary-freq').fill('5')
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  release()
  for (const b of locked) await expect(b).toBeEnabled()
})

test('同一列後來存成功：舊的失敗通知自己消失；別列存成功不影響', async ({ page }) => {
  const { drawer, release } = await heldApply(page, 1)
  await drawer.getByRole('button', { name: '下一列' }).click()
  release()
  await expect(page.getByTestId('ws-apply-failed')).toBeVisible()
  await drawer.getByTestId('summary-freq').fill('9')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toBeVisible()
  await expect(page.getByTestId('ws-apply-failed')).toBeVisible()
  await drawer.getByRole('button', { name: '上一列' }).click()
  await drawer.getByTestId('summary-freq').fill('3')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toBeVisible()
  await expect(page.getByTestId('ws-apply-failed')).toHaveCount(0)
})

test('打開別份工時表：畫面不顯示這一份的失敗通知，回來才看得到', async ({ page }) => {
  const OTHER = 'ws-other'
  const [mine] = MOCK_CASES.items
  const { drawer, release } = await heldApply(page, Infinity, Object.assign(new FakeDrafts(), { cases: { total: 2, items: [mine,
    { ...mine, process_version_id: 'pv-o', worksheet_id: OTHER, process_name: '另一份', sku_id: 'sk2', sku_name: 'SKU 002',
      versions: [{ ...mine.versions[0], process_version_id: 'pv-o', worksheet_id: OTHER }] }] } }))
  await page.route(`**/worksheets/${OTHER}**`, route => route.fallback({ url: route.request().url().replace(OTHER, WS) }))
  await drawer.getByRole('button', { name: '下一列' }).click()
  release()
  const note = page.getByTestId('ws-apply-failed')
  await expect(note).toBeVisible()
  const open = async (name: string) => {
    await page.getByRole('button', { name: '← 返回工時表清單' }).click()
    await page.getByTestId('case-row-sku').filter({ hasText: name }).click()
    await page.getByRole('button', { name: '編輯工時表' }).click()
    await page.getByTestId('ws-step-4').click()
    await expect(page.getByTestId('draft-area')).toBeVisible()
  }
  await open('另一份')
  await expect(page.getByTestId('case-context-bar')).toContainText('另一份')
  await expect(note).toHaveCount(0)
  await open('工作區測試')
  await expect(note).toBeVisible()
})

test('句子沒寫「一次」、列數剛好等於 Excel 數量：每一列都看得到 Excel 數量的說明，不叫人把每一列設成 N', async ({ page }) => {
  // 「拿 2 顆螺絲放到治具，然後放到上蓋」拆成拿、放、拿、放：同動作合計也是 2，但其實每一列都要做 2 次
  const fake = new FakeDrafts()
  const place = { ...GM, p5: { p_base_code: 'p_simple' } }
  for (const [i, cycle] of [GM, place, GM, place].entries())
    fake.add({ cycle, narrative: `第 ${i + 1} 步`, object_vocab_id: 'v', frequency: 1 }, { group_key: 'g', order_in_group: i, source: 'ai_service',
      parse_snapshot: { complete: true, issues: [], quantity: { excel: 2, rule: '3', applied: false, reason: 'ai_expanded' } } } as never)
  await install(page, fake)
  await enterWorkspace(page)
  const notes = page.getByTestId('draft-quantity')
  await expect(notes).toHaveCount(4)
  for (const n of await notes.all()) {
    await expect(n).toContainText('AI 已展開成相同物件的多個動作')
    await expect(n).not.toContainText(/設成 ?2|改成 ?2|每一?列/)
  }
})

test('AI 拆成好幾列的提醒：說明請確認每一列，不出現數字建議與「採用」', async ({ page }) => {
  const fake = new FakeDrafts()
  const say = (screw_fix: boolean) => [{ code: 'object_count', severity: 'hint', field: null, detail: countNote({ advice: 'ask_rows', reason: screw_fix ? null : 'several_rows', screw_fix }) }]
  for (const fix of [false, true]) fake.extraIssues[fake.add({ cycle: GM, narrative: '拿' }).id] = say(fix)
  await install(page, fake)
  await enterWorkspace(page)
  const hint = page.getByTestId('draft-object-count')
  await expect(hint.first()).toContainText('同一個動作有好幾列')
  await expect(hint.nth(1)).toContainText('鎖附有好幾列')
  await expect(page.getByTestId('object-count-adopt')).toHaveCount(0)
  await expect(page.getByTestId('object-count-skip')).toHaveCount(2)
})

test('已寫入的列：清掉 M 動作後套用，不可以說「剛在別處更新過」', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(oneM(null))
  await openDrawer(page, fake, 'work-edit')
  const drawer = drawerOf(page)
  await drawer.getByTestId('flow-item-M').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await modal.locator('select').first().selectOption('')
  await modal.getByRole('button', { name: '✕' }).click()
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  await drawer.getByTestId('drawer-wi-group').fill('換名稱')  // 有衝突時「套用」不能按
  await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
})

test('清單重新讀取失敗：抽屜與表上的採用、批次、確認都鎖住，按「重新讀取」成功後恢復', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  fake.add({ cycle: GM, narrative: '乙', frequency: 1 }, { source: 'ai_service', parse_snapshot: { complete: true, issues: [], object_count: { n: 4, evidence: '一次拿 4 個' } } } as never)
  await openDrawer(page, fake, 'draft-edit')
  await onCompute(page, fake, 'confirmed', 45)
  let broken = true
  await page.route(`**/api/v2/worksheets/${WS}/drafts`, route => (broken && route.request().method() === 'GET'
    ? route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: { code: 'INTERNAL', message: 'x' } }) }) : route.fallback()))
  const drawer = drawerOf(page)
  await drawer.getByTestId('summary-freq').fill('3')
  await recompute(page)
  await expect(drawer.getByTestId('drawer-reload')).toBeVisible({ timeout: 15_000 })
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await page.getByTestId('ws-step-4').dispatchEvent('click')
  await expect(page.getByTestId('work-reread-failed')).toBeVisible()
  for (const id of ['object-count-adopt', 'draft-confirm-all', 'object-count-skip']) await expect(page.getByTestId(id)).toBeDisabled()
  broken = false
  await drawer.getByTestId('drawer-reload').click()
  await expect(page.getByTestId('work-reread-failed')).toHaveCount(0)
  await expect(page.getByTestId('object-count-adopt')).toBeEnabled()
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  expect(sent(fake)).toMatchObject({ frequency: 3, distance_status: 'confirmed', cycle: { m3: { m_components: [{ distance_cm: 45 }] } } })
})

test('確認時重算後仍缺距離（清單上只看得到「要重算」）：被擋的列與原因留在畫面上', async ({ page }) => {
  const fake = new FakeDrafts()
  const d = fake.add({ cycle: GM, narrative: '甲', to_vocab_id: 'v', distance_status: 'confirmed' })
  fake.extraIssues[d.id] = [{ code: 'compute_stale', severity: 'auto', field: null, detail: {} }]
  await install(page, fake)
  await page.route('**/work-rows/confirm', route => route.fulfill({ status: 409, contentType: 'application/json',
    body: JSON.stringify({ error: { code: 'ROWS_BLOCKED', message: 'x', detail: { code: 'ROWS_BLOCKED', blocked_count: 1,
      rows: [{ row_id: d.id, codes: ['distance_missing'] }] } } }) }))
  await enterWorkspace(page)
  const reread = page.waitForResponse('**/work-rows')
  await page.getByTestId('draft-confirm-all').click()
  await reread
  await expect(page.getByTestId('blocked-group-distance_missing')).toBeVisible()
  await expect(page.getByTestId('draft-row')).toHaveAttribute('data-flagged', 'true')
  await expect(page.getByTestId('blocked-group-distance_missing')).toContainText('先到步驟 3 按「計算」，再看缺哪一格')
  // 還沒重算就標「手動」：重算後可能又被取消，先留著；重算過、不再要重算了才拿掉
  await page.getByTestId('draft-edit').click()
  await drawerOf(page).getByTestId('drawer-distance').selectOption('manual')
  await drawerOf(page).getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  await expect(drawerOf(page)).toContainText('草稿已更新')  // 等存檔回來，抽屜重新載入後再改
  await expect(page.getByTestId('blocked-group-distance_missing')).toBeVisible()
  fake.extraIssues[d.id] = []
  const again = page.waitForResponse('**/work-rows')
  await drawerOf(page).getByTestId('drawer-distance').selectOption('not_applicable')
  await drawerOf(page).getByTestId('drawer-apply').click()
  await again
  await expect(page.getByTestId('blocked-group-distance_missing')).toHaveCount(0)
})

// ── 2027-01-02：真實 AI 列型 ──

test('單句輸入：沒有主動選手別就送空值；選了才送，送出後回到「依句子」', async ({ page }) => {
  const fake = new FakeDrafts()
  await install(page, fake)
  const bodies: Array<Record<string, unknown>> = []
  page.on('request', r => { if (r.url().endsWith('/drafts/from-sentence')) bodies.push(JSON.parse(r.postData() ?? '{}')) })
  await enterWorkspace(page)
  await toInput(page)
  await page.getByTestId('input-mode-sentence').click()
  for (const pick of [null, 'LH', null]) {
    if (pick) await page.getByTestId('sentence-hand').selectOption(pick)
    await page.getByTestId('sentence-text').fill('左手拿起螺絲放到治具')
    await page.getByTestId('sentence-submit').click()
    await expect(page.getByTestId('sentence-text')).toHaveValue('')
    await expect(page.getByTestId('sentence-hand')).toHaveValue('')
  }
  expect(bodies.map(b => b.hand)).toEqual([null, 'LH', null])
})

test('手別未填的列看得出來，抽屜顯示「未填」，填了才送；沒填時改別欄也不會變成右手', async ({ page }) => {
  const fake = new FakeDrafts()
  const d = fake.add({ cycle: GM, narrative: '甲', hand: null }, { source: 'ai_service' })
  fake.extraIssues[d.id] = [{ code: 'hand_missing', severity: 'hint', field: 'hand', detail: {} }]
  await install(page, fake)
  await enterWorkspace(page)
  await expect(page.getByTestId('work-issue-hand_missing')).toHaveText('手別未填')
  await page.getByTestId('draft-edit').click()
  const drawer = drawerOf(page)
  await expect(drawer.getByTestId('flow-hand')).toHaveValue('')
  await drawer.getByTestId('drawer-wi-group').fill('上料')
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  expect(sent(fake)).toMatchObject({ hand: null, wi_group: '上料' })
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')  // 存檔回來、抽屜重新載入後再改
  await drawer.getByTestId('flow-hand').selectOption('LH')
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(2)
  expect(sent(fake, 1)).toMatchObject({ hand: 'LH' })
})

test('手別、名稱片段與鎖附沒選對的提醒：說明要做什麼，可以略過', async ({ page }) => {
  const fake = new FakeDrafts()
  const say = (code: string, detail: Record<string, unknown>) => {
    fake.extraIssues[fake.add({ cycle: GM, narrative: code }, { source: 'ai_service' }).id] = [{ code, severity: 'hint', field: null, detail }]
  }
  say('hand_differs', { said: 'LH', hand: 'RH' })
  say('hand_unclear', {})
  say('name_fragment', { fragments: { to: '子鎖' } })
  say('object_count', countNote({ advice: 'choose_fix', n: 8 }))
  say('object_count', countNote({ advice: 'choose_fix', n: null }))
  say('object_count', countNote({ advice: 'ask', reason: 'other_hand' }))
  await install(page, fake)
  await enterWorkspace(page)
  await expect(page.getByTestId('draft-hand_differs')).toContainText('句子寫左手，這一列用的是選的右手')
  await expect(page.getByTestId('draft-hand_unclear')).toContainText('看不出這一列用哪隻手')
  await expect(page.getByTestId('draft-name_fragment')).toContainText('到哪裡「子鎖」')
  const count = page.getByTestId('draft-object-count')
  await expect(count.nth(0)).toContainText(/先在 X 格選「鎖附」（選了之後才會出現重複欄位），再把「同一次拿住，動作重複幾次」設成 8/)
  await expect(count.nth(1)).not.toContainText('設成')
  await expect(count.nth(2)).toContainText('另一隻手那句還沒補')
  for (const code of ['hand_differs', 'hand_unclear', 'name_fragment']) {
    await page.getByTestId(`${code}-skip`).click()
    await expect.poll(() => fake.dismissCalls.at(-1)?.code).toBe(code)
  }
})

test('Excel 預填之後改過次數：改說「原預填 8，已改為 1」', async ({ page }) => {
  const fake = new FakeDrafts()
  const snap = { complete: true, quantity: { excel: 8, rule: '2', applied: true, reason: null } }
  fake.add({ cycle: GM, narrative: '甲', frequency: 8 }, { source: 'imported', parse_snapshot: snap })
  fake.add({ cycle: GM, narrative: '乙', frequency: 1 }, { source: 'imported', parse_snapshot: snap })
  await install(page, fake)
  await enterWorkspace(page)
  const q = page.getByTestId('draft-quantity')
  await expect(q.nth(0)).toContainText('已預填')
  await expect(q.nth(1)).toContainText('原預填 8，已改為 1')
  await expect(q.nth(1)).not.toContainText('已預填')
})

test('改了格位再按 Esc：只關格位視窗，不問、不關抽屜；輸入法選字時的 Esc 不算；再按一次才問要不要放棄', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  await openDrawer(page, fake, 'draft-edit')
  const drawer = drawerOf(page)
  const asked: string[] = []
  page.on('dialog', d => { asked.push(d.message()); void d.dismiss() })
  await drawer.getByTestId('flow-item-M').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  await modal.locator('select').nth(1).selectOption('45')
  const composing = () => page.evaluate(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true })))
  await composing()
  await expect(modal).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
  await expect(drawer).toBeVisible()
  expect(asked).toEqual([])
  await composing()
  await page.waitForTimeout(100)
  expect(asked).toEqual([])
  await page.keyboard.press('Escape')
  await expect.poll(() => asked.length).toBe(1)
  await expect(drawer).toBeVisible()
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  expect(fake.patches[0]).toMatchObject({ content: { cycle: { m3: { m_components: [{ distance_cm: 45 }] } } } })
})

const WIDE = { seq: 'CM', rule_set_code: 'MINIMOST_FACTORY_V2', a0: { reach_cm: 5, twist_deg: 0, foot_cm: 0 }, g2: { g_code: 'g_simple' },
  m3: { m_components: [{ verb_code: 'm_push', distance_cm: 30 }, { verb_code: 'm_push', distance_cm: 12 }] } }
const dist = (c: unknown) => {
  const x = c as { a0: { reach_cm: number }; m3: { m_components: Array<{ distance_cm: number }> } }
  return [x.a0.reach_cm, ...x.m3.m_components.map(m => m.distance_cm)]
}

test('草稿抽屜選「此動作無距離」：試算馬上用距離 0，並說明清掉了什麼；不標了就回到原本的值', async ({ page }) => {
  const fake = new FakeDrafts()
  oneDraft(fake, null)
  const asked: number[] = []
  page.on('request', r => {
    const m = r.url().endsWith('/minimost/calculate') && JSON.parse(r.postData() ?? '{}').m3?.m_components?.[0]
    if (m) asked.push(m.distance_cm)
  })
  await openDrawer(page, fake, 'draft-edit')
  const drawer = drawerOf(page)
  await expect.poll(() => asked.length).toBe(1)
  const before = asked[0]
  expect(before).toBeGreaterThan(0)
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await expect(drawer.getByTestId('drawer-no-distance-zero')).toBeVisible()
  await expect.poll(() => asked.at(-1)).toBe(0)
  await expect(drawer.getByTestId('cleared-distance')).toContainText(`移動 ${before} cm`)
  await drawer.getByTestId('drawer-distance').selectOption('')
  await expect(drawer.getByTestId('cleared-distance')).toHaveCount(0)
  await expect.poll(() => asked.at(-1)).toBe(before)
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => fake.patches.length).toBe(1)
  await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
  await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
  await expect(drawer.getByTestId('cleared-distance')).toContainText('標無距離後已清為 0')
  await expect(page.getByTestId('draft-row').first().getByTestId('cleared-distance')).toContainText(`移動 ${before} cm`)
})

for (const save of ['once', 'twice'] as const) {
  test(`草稿抽屜：無距離改「手動」保留 0，${save === 'once' ? '還沒套用就改' : '套用過再改'}，都告訴後端這個 0 是人認可的`, async ({ page }) => {
    const fake = new FakeDrafts()
    oneDraft(fake, null)
    fake.drafts[0].content = { ...fake.drafts[0].content, cycle: WIDE } as never
    await openDrawer(page, fake, 'draft-edit')
    const drawer = drawerOf(page)
    await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
    if (save === 'twice') {
      await drawer.getByTestId('drawer-apply').click()
      await expect(drawer.getByTestId('drawer-msg')).toContainText('草稿已更新')
      expect(dist((fake.patches[0].content as { cycle: unknown }).cycle), '送原本的值，由後端清並記下').toEqual([5, 30, 12])
    }
    await drawer.getByTestId('drawer-distance').selectOption('manual')
    await expect(drawer.getByTestId('cleared-distance')).toContainText('移動 30 cm')
    await drawer.getByTestId('drawer-apply').click()
    await expect.poll(() => fake.patches.length).toBe(save === 'once' ? 1 : 2)
    const sent = fake.patches.at(-1) as { content: { cycle: unknown; distance_status: string }; distances_seen?: boolean }
    expect(sent.content.distance_status).toBe('manual')
    expect(dist(sent.content.cycle)).toEqual([0, 0, 0])
    expect(sent.distances_seen, '一次套用：後端沒看過「無距離」，要講明').toBe(true)
  })
}

test('已寫入列的抽屜：無距離改「手動」保留 0；試算期間鎖住欄位，關掉抽屜就不套用', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ ...oneM(null), cycle: { ...(oneM(null).cycle as object), slot_inputs: WIDE } })
  await install(page, fake)
  let hold = false
  let release = () => {}
  await page.route('**/api/v2/minimost/calculate', async route => {
    const c = JSON.parse(route.request().postData() ?? '{}')
    if (hold && c.m3?.m_components?.length === 2) await new Promise<void>(ok => { release = ok })  // 兩段 M＝按「套用」送的那一次
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seq: 'CM', total_tmu: 7, total_seconds: 1, tech_line: 'x' }) })
  })
  await enterWorkspace(page)
  const row = page.getByTestId('work-row').first()
  const drawer = drawerOf(page)
  const before = await row.textContent()
  const open = async () => {
    await row.getByTestId('work-edit').click()
    await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
    await drawer.getByTestId('drawer-distance').selectOption('manual')
    await expect(drawer.getByTestId('cleared-distance')).toContainText('移動 30 cm')
    await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
  }
  await open()
  hold = true
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-distance')).toBeDisabled()
  page.once('dialog', d => void d.accept())
  await drawer.getByTestId('row-drawer-close').click()
  await expect(drawer).toHaveCount(0)
  hold = false
  release()
  await page.waitForTimeout(300)
  expect(await row.textContent(), '離開後回來的試算不套用').toBe(before)
  await open()
  await drawer.getByTestId('drawer-apply').click()
  const saved = await saveNow(page, fake, 1)
  expect(saved).toMatchObject({ distance_status: 'manual' })
  expect(dist(saved.cycle)).toEqual([0, 0, 0])
})

test('等後端試算時這一列在別處被改過：抽屜與距離表都不套用並說明；距離表試算時「手動」按不下去', async ({ page }) => {
  await page.setViewportSize({ width: 2400, height: 1000 })
  const fake = new FakeDrafts()
  fake.rows.push({ ...oneM(null), cycle: { ...(oneM(null).cycle as object), slot_inputs: WIDE } })
  await install(page, fake)
  const waiting: Array<() => void> = []
  await page.route('**/api/v2/minimost/calculate', async route => {
    const c = JSON.parse(route.request().postData() ?? '{}')
    if (c.m3?.m_components?.length === 2 && dist(c).every(x => x === 0)) await new Promise<void>(ok => { waiting.push(ok) })  // 標無距離的試算
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seq: 'CM', total_tmu: 7, total_seconds: 1, tech_line: 'x' }) })
  })
  await enterWorkspace(page)
  await openSection(page, 'distance')
  await page.getByTestId('distance-toggle').click()
  const status = page.getByTestId('distance-status').first()
  const drawer = drawerOf(page)
  // 抽屜套用中，距離表先標了「手動」：以後按的為準
  await page.getByTestId('work-row').first().getByTestId('work-edit').click()
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await drawer.getByTestId('drawer-apply').click()
  await expect.poll(() => waiting.length).toBe(1)
  await page.getByTestId('distance-mark-manual').first().click()
  await expect(status).toContainText('手動')
  waiting[0]()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('這一列剛在別處改過')
  await expect(status).toContainText('手動')
  page.once('dialog', d => void d.accept())
  await drawer.getByTestId('row-drawer-close').click()
  // 距離表試算中，抽屜先改了作業名稱
  await page.getByTestId('distance-mark-na').first().click()
  await expect.poll(() => waiting.length).toBe(2)
  await expect(page.getByTestId('distance-mark-manual').first()).toBeDisabled()
  await page.getByTestId('work-row').first().getByTestId('work-edit').click()
  await drawer.getByTestId('drawer-wi-group').fill('改過')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  waiting[1]()
  await expect(page.getByTestId('distance-msg')).toContainText('這一列剛在別處改過')
  await expect(status).toContainText('手動')
  const saved = await saveNow(page, fake, 1)
  expect(saved).toMatchObject({ distance_status: 'manual', wi_group: '改過' })
  expect(dist(saved.cycle)).toEqual([5, 30, 12])
})

test('同一把工具有好幾列：請人確認是每支一列還是拿、放各一列，沒有採用鈕', async ({ page }) => {
  const fake = new FakeDrafts()
  const d = fake.add({ cycle: GM, narrative: '放回起子' }, { source: 'ai_service' })
  fake.extraIssues[d.id] = [{ code: 'object_count', severity: 'hint', field: null, detail: countNote({ advice: 'ask_tool_rows', evidence: [] }) }]
  await install(page, fake)
  await enterWorkspace(page)
  const row = page.getByTestId('draft-row').first()
  await expect(row).toContainText('次數請確認：AI 對同一種工具回了好幾列，分不出是每支一列，還是拿、放各一列')
  await expect(row).toContainText('目前是 1')
  await expect(row.getByTestId('object-count-skip')).toBeVisible()
  await expect(row.getByTestId('object-count-adopt')).toHaveCount(0)
})

test('少了拿的那一列：說明要新增哪一列、做幾次，按略過才消失', async ({ page }) => {
  const fake = new FakeDrafts()
  const d = fake.add({ cycle: GM, narrative: '鎖附' }, { source: 'ai_service' })
  fake.extraIssues[d.id] = [{ code: 'pick_missing', severity: 'hint', field: null, detail: { n: 8, name: '螺絲', evidence: '一次拿 8 顆螺絲' } }]
  await install(page, fake)
  await enterWorkspace(page)
  const hint = page.getByTestId('draft-pick_missing')
  await expect(hint).toContainText('少了拿「螺絲」的那一列')
  await expect(hint).toContainText('設成 8')
  await page.getByTestId('pick_missing-skip').click()
  await expect.poll(() => fake.dismissCalls).toEqual([{ id: d.id, code: 'pick_missing' }])
})

for (const where of ['drawer', 'panel'] as const) {
  test(`已寫入的列在${where === 'drawer' ? '抽屜' : '距離表'}標「無距離」：存檔前就是 0、工時由後端重算，編輯器放不下的內容保留`, async ({ page }) => {
    const fake = new FakeDrafts()
    fake.rows.push({ ...oneM(null), cycle: { ...(oneM(null).cycle as object), slot_inputs: WIDE } })
    await install(page, fake)
    await page.route('**/api/v2/minimost/calculate', route => {
      const c = JSON.parse(route.request().postData() ?? '{}')
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seq: 'CM',
        total_tmu: c.seq === 'CM' && dist(c).every(x => x === 0) && c.m3.m_components.length === 2 ? 7 : 99, total_seconds: 1, tech_line: 'x' }) })
    })
    await enterWorkspace(page)
    const row = page.getByTestId('work-row').first()
    if (where === 'drawer') {
      await row.getByTestId('work-edit').click()
      await drawerOf(page).getByTestId('drawer-distance').selectOption('not_applicable')
      await drawerOf(page).getByTestId('drawer-apply').click()
    } else {
      await openSection(page, 'distance')
      await page.getByTestId('distance-toggle').click()
      await page.getByTestId('distance-mark-na').first().click()
    }
    await expect(row).toContainText('7 TMU')
    const saved = await saveNow(page, fake, 1)
    expect(saved).toMatchObject({ distance_status: 'not_applicable' })
    expect(dist(saved.cycle)).toEqual([0, 0, 0])
  })
}

test('距離表標「無距離」：改標「手動」保留 0 並說明原本多少，不還原；後端算不出來就不標', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push({ ...oneM(null), cycle: { ...(oneM(null).cycle as object), slot_inputs: WIDE } })
  await install(page, fake)
  let fail = true
  await page.route('**/api/v2/minimost/calculate', route => route.fulfill(fail
    ? { status: 500, contentType: 'application/json', body: JSON.stringify({ error: { code: 'INTERNAL', message: 'x' } }) }
    : { status: 200, contentType: 'application/json', body: JSON.stringify({ seq: 'CM', total_tmu: 7, total_seconds: 1, tech_line: 'x' }) }))
  await enterWorkspace(page)
  await openSection(page, 'distance')
  await page.getByTestId('distance-toggle').click()
  await page.getByTestId('distance-mark-na').first().click()
  await expect(page.getByTestId('distance-msg')).toBeVisible()
  await expect(page.getByTestId('distance-status').first()).not.toContainText('此動作無距離')
  fail = false
  await page.getByTestId('distance-mark-na').first().click()
  await expect(page.getByTestId('distance-status').first()).toContainText('此動作無距離')
  await page.getByTestId('distance-mark-manual').first().click()
  await expect(page.getByTestId('distance-status').first()).toContainText('手動')
  await expect(page.getByTestId('cleared-distance').first()).toContainText('移動 30 cm')
  const saved = await saveNow(page, fake, 1)
  expect(saved).toMatchObject({ distance_status: 'manual' })
  expect(dist(saved.cycle)).toEqual([0, 0, 0])
  await page.getByTestId('distance-mark-na').first().click()
  await expect(page.getByTestId('distance-status').first()).toContainText('此動作無距離')
  expect(dist((await saveNow(page, fake, 2)).cycle)).toEqual([0, 0, 0])
  await page.getByTestId('distance-mark-manual').first().click()
  expect(dist((await saveNow(page, fake, 3)).cycle)).toEqual([0, 0, 0])
})

// ── 已寫入的列取消「無距離」（2027-01-02）：改回未標示＝放回標記前的 A、M 距離 ──
const CM_30 = { ...CM_FULL, a0: { ...(CM_FULL.a0 as object), reach_cm: 30 }, m3: slot({ m_components: [M1(30)] }) }
const GM_30 = { ...GM, a0: { reach_cm: 30, twist_deg: 0, foot_cm: 0 }, a3: { reach_cm: 0, twist_deg: 0, foot_cm: 30 }, a6: { reach_cm: 0, twist_deg: 0, foot_cm: 0 },
  b1: { b_code: null }, b4: { b_code: null }, p5: { p_base_code: 'p_loose' } }
const a0m = (c: unknown) => {
  const x = c as { seq: string; a0: { reach_cm: number }; a3?: { foot_cm: number }; m3?: { m_components: Array<{ distance_cm: number }> } }
  return [x.a0.reach_cm, x.seq === 'GM' ? x.a3!.foot_cm : x.m3!.m_components[0].distance_cm]
}
const zeroOf = (c: typeof CM_30 | typeof GM_30) => ({ ...c, a0: { ...(c.a0 as object), reach_cm: 0 },
  ...('m3' in c ? { m3: slot({ m_components: [M1(0)] }) } : { a3: { reach_cm: 0, twist_deg: 0, foot_cm: 0 } }) })
const fullRow = (cycle: unknown, over: Record<string, unknown> = {}) => cmRow({ distance_status: null, to_vocab_id: 'v', ...over,
  cycle: { ...(cmRow().cycle as object), seq_kind: (cycle as { seq: string }).seq, slot_inputs: cycle } })
type DistanceSlots = Record<'a0' | 'a3' | 'a6', { reach_cm?: number; foot_cm?: number } | null | undefined> & { seq: string; m3?: { m_components?: Array<{ distance_cm?: number }> } | null }
const tmuByDistance = (cycle: unknown): number => {
  const c = cycle as DistanceSlots
  return [c.a0, c.a3, c.a6].reduce((n, a) => n + (a?.reach_cm ?? 0) + (a?.foot_cm ?? 0), 1)
    + (c.m3?.m_components ?? []).reduce((n, m) => n + (m.distance_cm ?? 0), 0)
}
/** 假後端的工時＝1＋距離總和；試算與存檔用同一個算法。 */
const calcByDistance = (page: Page, fake: FakeDrafts) => {
  fake.tmuOf = tmuByDistance
  return page.route('**/api/v2/minimost/calculate', route => {
    const c = JSON.parse(route.request().postData() ?? '{}')
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ seq: c.seq, total_tmu: tmuByDistance(c), total_seconds: 1, tech_line: 'x' }) })
  })
}

for (const [seq, cycle] of [['CM', CM_30], ['GM', GM_30]] as const) for (const where of ['抽屜', '距離表', '重新載入後'] as const) {
  test(`已寫入的列（${seq}，${where}標無距離）：改回未標示就放回標記前的距離與工時，中間改的次數留著`, async ({ page }) => {
    const fake = new FakeDrafts()
    fake.rows.push(where === '重新載入後'
      ? fullRow(zeroOf(cycle), { distance_status: 'not_applicable', cleared_distance: seq === 'CM' ? { a0: [30, 0], m3: [30] } : { a0: [30, 0], a3: [0, 30] } })
      : fullRow(cycle))
    await install(page, fake)
    await calcByDistance(page, fake)
    await enterWorkspace(page)
    const row = page.getByTestId('work-row').first()
    const drawer = drawerOf(page)
    if (where === '距離表') {
      await openSection(page, 'distance')
      await page.getByTestId('distance-toggle').click()
      await page.getByTestId('distance-mark-na').first().click()
      await expect(page.getByTestId('distance-status').first()).toContainText('此動作無距離')
    }
    await row.getByTestId('work-edit').click()
    if (where === '抽屜') {
      await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
      await drawer.getByTestId('drawer-apply').click()
      await expect(drawer.getByTestId('drawer-msg')).toBeVisible()
      await expect(row).toContainText('1 TMU')
    }
    await expect(drawer.getByTestId('cleared-distance')).toContainText('取得 30 cm')
    await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    await drawer.getByTestId('summary-freq').fill('4')
    await drawer.getByTestId('drawer-apply').click()
    await expect(drawer.getByTestId('cleared-distance')).toContainText('取得 30 cm')
    await drawer.getByTestId('drawer-distance').selectOption('')
    await drawer.getByTestId('drawer-apply').click()
    await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    await expect(drawer.getByTestId('drawer-conflict')).toHaveCount(0)
    await expect(drawer.getByTestId('cleared-distance')).toHaveCount(0)
    const saved = await saveNow(page, fake, 1)
    expect(saved).toMatchObject({ distance_status: null, frequency: 4 })
    expect(a0m(saved.cycle)).toEqual([30, 30])
    await expect(row).toContainText('61 TMU')
  })
}

test('已寫入的列取消「無距離」：編輯器放不下的兩段 M 也原樣放回', async ({ page }) => {
  const fake = new FakeDrafts()
  const zero = { ...WIDE, a0: { ...WIDE.a0, reach_cm: 0 }, m3: { m_components: WIDE.m3.m_components.map(m => ({ ...m, distance_cm: 0 })) } }
  fake.rows.push({ ...oneM('not_applicable'), cleared_distance: { a0: [5, 0], m3: [30, 12] }, cycle: { ...(oneM(null).cycle as object), slot_inputs: zero } })
  await openDrawer(page, fake, 'work-edit')
  await calcByDistance(page, fake)
  const drawer = drawerOf(page)
  await drawer.getByTestId('drawer-distance').selectOption('')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toBeVisible()
  expect(dist((await saveNow(page, fake, 1)).cycle)).toEqual([5, 30, 12])
})

for (const then of ['manual', '0', '45'] as const) {
  test(`已寫入的列取消「無距離」之後的例外（${then}）：人看著 0 改的手動維持 0；人後來填的值不被蓋掉`, async ({ page }) => {
    const fake = new FakeDrafts()
    fake.rows.push(fullRow(zeroOf(CM_30), { distance_status: 'not_applicable', cleared_distance: { a0: [30, 0], m3: [30] } }))
    await openDrawer(page, fake, 'work-edit')
    await calcByDistance(page, fake)
    const drawer = drawerOf(page)
    const apply = async () => { await drawer.getByTestId('drawer-apply').click(); await expect(drawer.getByTestId('drawer-apply')).toBeDisabled() }
    if (then === 'manual') {
      await drawer.getByTestId('drawer-distance').selectOption('manual')
      await apply()
      await expect(drawer.getByTestId('cleared-distance')).toContainText('移動 30 cm')
      expect(a0m((await saveNow(page, fake, 1)).cycle)).toEqual([0, 0])
      return
    }
    await drawer.getByTestId('drawer-distance').selectOption('')
    await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
    const cm = await pickable(page, Number(then))
    await pickM(page, cm)
    await apply()
    // 再標、再取消：放回的是最後填的值
    await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
    await apply()
    await drawer.getByTestId('drawer-distance').selectOption('')
    await apply()
    expect(a0m((await saveNow(page, fake, 1)).cycle)).toEqual([30, Number(cm)])
  })
}

test('已寫入的列：標著「無距離」時換了 M 的動作，取消後 A 放回、M 不放回（舊動作的距離不適用）', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(fullRow(zeroOf(CM_30), { distance_status: 'not_applicable', cleared_distance: { a0: [30, 0], m3: [30] } }))
  await openDrawer(page, fake, 'work-edit')
  await calcByDistance(page, fake)
  const drawer = drawerOf(page)
  await drawer.getByTestId('flow-item-M').getByRole('button').first().click()
  const verb = page.locator('[data-slot-modal]').locator('select').first()
  await verb.selectOption((await verb.locator('option').evaluateAll(os => os.map(o => (o as HTMLOptionElement).value))).find(v => v && v !== 'm_push')!)
  await page.locator('[data-slot-modal]').getByRole('button', { name: '✕' }).click()
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await expect(drawer.getByTestId('cleared-distance')).not.toContainText('M3')
  await drawer.getByTestId('drawer-distance').selectOption('')
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  expect(a0m((await saveNow(page, fake, 1)).cycle)).toEqual([30, 0])
})
/** M 距離選單裡最接近 `cm` 的選項。 */
async function pickable(page: Page, cm: number) {
  await drawerOf(page).getByTestId('flow-item-M').getByRole('button').first().click()
  const modal = page.locator('[data-slot-modal]')
  const all = await modal.locator('select').nth(1).locator('option').evaluateAll(os => os.map(o => Number((o as HTMLOptionElement).value)))
  await modal.getByRole('button', { name: '✕' }).click()
  return String(all.filter(v => !Number.isNaN(v) && v !== 30).sort((a, b) => Math.abs(a - cm) - Math.abs(b - cm))[0])
}

// 引擎現在最多收 2 個 P 附加，但畫面不可以自己丟掉第三個；其餘內容（人工指定值、各格重複次數、不認得的欄位）也一樣
const RICH = {
  GM: { ...GM_30, g2: { g_code: 'g_simple', repeat_count: 3, manual_override: { tmu: 9, reason: 'x' } }, p5: { p_base_code: 'p_loose', p_addon_codes: ['a', 'b', 'c'], repeat_count: 2 } },
  CM: { ...CM_FULL, a0: { reach_cm: 30, twist_deg: 45, foot_cm: 0, manual_override: { tmu: 4, reason: 'y' } }, m3: { ...slot({ m_components: [M1(30), M1(12)] }), repeat_count: 3 },
    i5: { i_code: 'i_none', repeat_count: 2 } },
}
for (const seq of ['GM', 'CM'] as const) for (const from of ['未標示', '手動、清掉過'] as const) {
  test(`已寫入的列（${seq}，${from}）：怎麼切換距離狀態，其他內容都原樣保留；連點兩次「套用」只送一次`, async ({ page }) => {
    const full = RICH[seq]
    const zero = { ...structuredClone(full), a0: { ...full.a0, reach_cm: 0 }, ...(seq === 'GM' ? { a3: { ...GM_30.a3, foot_cm: 0 } } : { m3: { ...RICH.CM.m3, m_components: [M1(0), M1(0)] } }) }
    const was = seq === 'GM' ? { a0: [30, 0], a3: [0, 30] } : { a0: [30, 0], m3: [30, 12] }
    const fake = new FakeDrafts()
    fake.rows.push(from === '未標示' ? fullRow(full) : fullRow(zero, { distance_status: 'manual', cleared_distance: was }))
    await openDrawer(page, fake, 'work-edit')
    await calcByDistance(page, fake)
    const drawer = drawerOf(page)
    const pick = (v: string) => drawer.getByTestId('drawer-distance').selectOption(v)
    let posts = 0
    page.on('request', r => { if (r.url().endsWith('/minimost/calculate') && JSON.stringify(JSON.parse(r.postData() ?? '{}')).includes('manual_override":{')) posts++ })
    const twice = async () => {
      await expect(drawer.getByTestId('drawer-apply')).toBeEnabled()
      await page.evaluate(() => { const b = document.querySelector<HTMLElement>('[data-testid="drawer-apply"]')!; b.click(); b.click() })
      await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
      await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
    }
    if (from !== '未標示') {
      await pick('')
      await pick('manual')
      await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()  // 沒套用又選回來＝沒動過
      await expect(drawer.getByTestId('cleared-distance')).toContainText('取得 30 cm')
    } else {
      await pick('not_applicable')
      await twice()
      expect(posts).toBe(1)
      const s = await saveNow(page, fake, 1)
      expect(s).toMatchObject({ cycle: zero, distance_status: 'not_applicable', cleared_distance: was })
    }
    await pick('')
    await pick('manual')
    await pick('not_applicable')
    await pick('')
    await twice()
    const saved = await saveNow(page, fake, from === '未標示' ? 2 : 1)
    expect(saved.cycle).toEqual(full)
    expect(saved.distance_status).toBe(null)
    expect('cleared_distance' in saved).toBe(false)
  })
}

test('已寫入的列：放回的原值後端算不出來時，「套用」停用並說明原因；改成算得出來的值就消失', async ({ page }) => {
  const fake = new FakeDrafts()
  fake.rows.push(fullRow(zeroOf(CM_30), { distance_status: 'not_applicable', cleared_distance: { a0: [30, 0], m3: [99] } }))
  await openDrawer(page, fake, 'work-edit')
  await calcByDistance(page, fake)
  const message = '[M_DISTANCE_RANGE] 距離 99.0cm 超出階梯值表（最大 75cm）'
  await page.route('**/api/v2/minimost/calculate', route => {
    const c = route.request().postDataJSON() as DistanceSlots
    return c.m3?.m_components?.some(m => m.distance_cm === 99)
      ? route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ error: { code: 'M_DISTANCE_RANGE', message, detail: { code: 'M_DISTANCE_RANGE', message } } }) })
      : route.fallback()
  })
  const drawer = drawerOf(page)
  const error = drawer.getByTestId('drawer-calc-error')
  await drawer.getByTestId('drawer-distance').selectOption('')
  await expect(error).toHaveText(zhTW.workbench.drawer.calcFailed.replace('{{reason}}', errorsZh.M_DISTANCE_RANGE as string))
  await expect(drawer.getByTestId('drawer-apply')).toBeDisabled()
  await drawer.getByTestId('drawer-distance').selectOption('not_applicable')
  await expect(error).toHaveCount(0)  // 選回原狀：沒有要套用的修改
  await drawer.getByTestId('drawer-distance').selectOption('')
  await expect(error).toBeVisible()
  await pickM(page, '45')
  await expect(error).toHaveCount(0)
  await drawer.getByTestId('drawer-apply').click()
  await expect(drawer.getByTestId('drawer-msg')).toContainText('還沒存檔')
  expect(a0m((await saveNow(page, fake, 1)).cycle)).toEqual([30, 45])
})
