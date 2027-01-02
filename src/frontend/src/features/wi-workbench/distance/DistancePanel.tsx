// 區域與距離（ADR-038 D5.2：前＝設定區域與同步、後＝物件歸區、算距離、確認套用）。
// MOST 只算公分；TMU 一律在套用（整份存檔）時由引擎重算。算出來的是建議，人確認後才寫進工時表。
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ApiError } from '../../../shared/api/client'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useActiveRuleSet } from '../../../shared/api/useActiveRuleSet'
import { TMU_SEC } from '../../../shared/config'
import { useCalculate } from '../api'
import { clearedDistances, distancesOf, zeroPayloadDistance } from '../cycle'
import { canMarkNoDistance, isDistanceUnmarked, sameCycle } from '../drafts/logic'
import { useWiStore, type Row } from '../store'
import { useWorkspace } from '../../../shared/workspace'
import { useRowNarr } from '../useRowNarr'
import { ClearedNote } from './ClearedNote'
import { DistanceSettingsPanel } from './DistanceSettingsPanel'
import {
  useDistanceMutations, useSuggestions, useWorksheetLayout, useWorksheetObjects,
  keys, useZoneMutations, type Suggestion,
} from './api'

export { MsgLine, type Msg } from './messages'
import { MsgLine, type Msg } from './messages'

/** 動態 i18n 鍵：值先過白名單格式、再確認鍵存在，否則退回 other（前端慣例）。 */
export function dynKey(i18n: { exists: (k: string) => boolean }, prefix: string, value: string | null | undefined): string {
  // 原因碼含數字（a6_over_threshold、m_over_75），所以白名單放寬到 a-z0-9_
  const v = value && /^[a-z0-9_]+$/.test(value) ? value : 'other'
  return i18n.exists(`${prefix}.${v}`) ? `${prefix}.${v}` : `${prefix}.other`
}

/** detail.rows／wi_row_ids 等結構化錯誤細節（ADR-034 信封的 error.detail）。 */
function errDetail(e: unknown): Record<string, unknown> {
  if (!(e instanceof ApiError)) return {}
  const d = (e.detail as { detail?: Record<string, unknown> } | null)?.detail
  return d && typeof d === 'object' ? d : {}
}

export function DistancePanel({ worksheetId, editable, admin, checkRequired }: {
  worksheetId: string; editable: boolean; admin: boolean; checkRequired: boolean
}) {
  const { t } = useTranslation()
  const unmarked = useWiStore(st => st.rows.filter(isDistanceUnmarked).length)
  // 核准要做距離檢查的工時表預設展開；其餘（舊工時表）收起，需要時再打開
  // 核准被擋時從步驟 4 帶過來的列：展開面板
  const focusCount = useWorkspace((s) => s.focusRowIds.length)
  const [open, setOpen] = useState(checkRequired || focusCount > 0)
  // 工時表資料晚到，或寫入後才開啟檢查：轉成 true 時自動展開一次
  useEffect(() => { if (checkRequired) setOpen(true) }, [checkRequired])
  const objects = useWorksheetObjects(worksheetId)
  const sku = objects.data?.sku_id
  // 工時表每次存檔／寫入／套用（revision 變了）後，物件清單與建議都可能跟著變 → 重新讀
  const rev = useWiStore(st => st.revisionNo)
  const qc = useQueryClient()
  const firstRev = useRef(true)
  useEffect(() => {
    if (firstRev.current) { firstRev.current = false; return }  // 第一次掛載時查詢本來就會讀
    void qc.invalidateQueries({ queryKey: keys.wsObjects(worksheetId) })
    void qc.invalidateQueries({ queryKey: keys.suggestions(worksheetId) })
  }, [rev, worksheetId, qc])
  return (
    <section className="bg-white rounded-xl border p-4 space-y-4" data-testid="distance-panel">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-semibold">{t('workbench.distance.title')}</h2>
        <span className={`text-xs ${unmarked && checkRequired ? 'text-red-600' : 'text-slate-500'}`} data-testid="distance-unmarked">
          {t('workbench.distance.unmarked', { count: unmarked })}
          {checkRequired && ` ${t('workbench.distance.checkRequired')}`}
        </span>
        <button type="button" className="ml-auto text-xs px-2 py-1 border rounded" data-testid="distance-toggle" aria-expanded={open}
          onClick={() => setOpen(o => !o)}>
          {open ? t('workbench.distance.collapse') : t('workbench.distance.expand')}
        </button>
      </div>
      {open && <p className="text-xs text-slate-500">{t('workbench.distance.hint')}</p>}
      {open && <>
      {/* ADR-040 V3：區域設定與 DSX 同步移到步驟 1 的「物件歸區」子步驟 */}
      <p className="text-xs text-slate-500" data-testid="zones-moved">{t('workbench.distance.zonesMoved')}</p>
      {sku && <ObjectsBlock sku={sku} ws={worksheetId} editable={editable} />}
      <SuggestionsBlock ws={worksheetId} editable={editable} />
      <DistanceSettingsPanel admin={admin} />
      </>}
    </section>
  )
}

// ── 物件歸區 ──────────────────────────────────────────────────────────────────

function ObjectsBlock({ sku, ws, editable }: { sku: string; ws: string; editable: boolean }) {
  const { t, i18n } = useTranslation()
  const objects = useWorksheetObjects(ws)
  const layout = useWorksheetLayout(ws)
  const m = useZoneMutations(ws)
  const [msg, setMsg] = useState<Msg>(null)
  const list = objects.data?.objects ?? []
  const unassigned = list.filter(o => !o.zone_id).length
  return (
    <div className="space-y-2" data-testid="objects-block">
      <div className="flex items-center gap-2">
        <h3 className="font-medium text-sm">{t('workbench.distance.objects.title')}</h3>
        <span className="text-xs text-slate-500">{t('workbench.distance.objects.counts', { total: list.length, unassigned })}</span>
      </div>
      <p className="text-xs text-slate-500">{t('workbench.distance.objects.hint')}</p>
      <MsgLine msg={msg} id="objects-msg" />
      <ul className="text-sm divide-y border rounded">
        {list.map(o => (
          <li key={o.vocab_item_id} className="px-2 py-1 flex items-center gap-2" data-testid="object-row">
            <span className="flex-1">{i18n.resolvedLanguage === 'en' && o.name_en ? o.name_en : o.name_zh}</span>
            <span className="text-xs text-slate-400">{t('workbench.distance.objects.usage', { roles: o.roles.join('/'), count: o.row_count })}</span>
            <select className="border rounded px-1 py-0.5 text-sm" disabled={!editable || m.assign.isPending} value={o.zone_id ?? ''}
              data-testid="object-zone"
              onChange={async e => {
                setMsg(null)
                try { await m.assign.mutateAsync([{ vocab_item_id: o.vocab_item_id, zone_id: e.target.value || null }]) }
                catch (err) { setMsg({ kind: 'err', text: resolveErrorMessage(err, i18n) }) }
              }}>
              <option value="">{t('workbench.distance.objects.noZone')}</option>
              {/* 只列這份工時表釘住的設置版本的區域（ADR-041 §3.5 修訂）；選項附 DSX 編號，同名也分得出來 */}
              {layout.data?.layout?.zones.map(z => <option key={z.id} value={z.id}>{`${z.name} · ${z.dsx_zone_code}`}</option>)}
            </select>
          </li>
        ))}
        {list.length === 0 && <li className="px-2 py-1 text-xs text-slate-400">{t('workbench.distance.objects.empty')}</li>}
      </ul>
    </div>
  )
}

// ── 距離建議、套用、逐列標示 ────────────────────────────────────────────────

/** 取得／移動／返回；「移動」是一般移動的 a3 或控制移動的 m3，一列只會有其中一個。 */
const SLOT_ORDER = [['a0'], ['a3', 'm3'], ['a6']] as const

function SuggestionCell({ s }: { s: Suggestion | undefined }) {
  const { t, i18n } = useTranslation()
  if (!s) return <td className="text-xs text-slate-300">—</td>
  const cls = s.status === 'suggested' ? 'text-slate-800' : s.status === 'needs_ie' ? 'text-amber-700' : 'text-slate-400'
  const src = (s.endpoints as { to?: { source?: string } })?.to?.source
  return (
    <td className={`text-xs ${cls}`} data-testid={`suggestion-${s.slot}`} data-status={s.status}>
      {s.distance_cm != null ? `${s.distance_cm} cm` : '—'}
      {s.status === 'suggested' && s.field && <span className="ml-1 text-slate-500">{t(dynKey(i18n, 'workbench.distance.field', s.field))}</span>}
      {s.status !== 'suggested' && <div>{t(dynKey(i18n, 'workbench.distance.reason', s.reason ?? s.status))}</div>}
      {src && s.status === 'suggested' && <div className="text-[10px] text-slate-400">{t(dynKey(i18n, 'workbench.distance.source', src))}</div>}
    </td>
  )
}

function SuggestionsBlock({ ws, editable }: { ws: string; editable: boolean }) {
  const { t, i18n } = useTranslation()
  const sug = useSuggestions(ws)
  const active = useActiveRuleSet()
  const calc = useCalculate()
  const m = useDistanceMutations(ws)
  const rows = useWiStore(s => s.rows)
  const updateRows = useWiStore(s => s.updateRows)
  const rowNarr = useRowNarr()
  // 步驟 4 核准被 DISTANCE_STATUS_MISSING 擋下時帶過來的列：標出並捲到第一列
  const focus = useWorkspace((st) => st.focusRowIds)
  const focusRef = useRef<HTMLTableRowElement | null>(null)
  useEffect(() => { if (focus.length) focusRef.current?.scrollIntoView({ block: 'center' }) }, [focus])
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [msg, setMsg] = useState<Msg>(null)
  const [flags, setFlags] = useState<Record<string, string>>({})

  const byRow = useMemo(() => {
    const out = new Map<string, Map<string, Suggestion>>()
    for (const s of sug.data?.items ?? []) {
      if (!out.has(s.wi_row_id)) out.set(s.wi_row_id, new Map())
      out.get(s.wi_row_id)!.set(s.slot, s)
    }
    return out
  }, [sug.data])
  // 一次 compute 的所有建議共用同一個 computed_at（後端在同一交易寫入），套用時拿它比對「看到的那一次」
  const computedAt = sug.data?.items?.[0]?.computed_at
  // 工時表 revision 變了（存檔、寫入、套用）：之前勾的列不一定還能套用，清掉
  const rev = useWiStore(s => s.revisionNo)
  useEffect(() => { setPicked(new Set()) }, [rev])
  const applicable = (id: string) => {
    const m2 = byRow.get(id)
    return !!m2 && [...m2.values()].every(s => s.status === 'suggested')
  }

  async function compute() {
    setMsg(null); setFlags({})
    try { await m.compute.mutateAsync(); setPicked(new Set()) } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }) }
  }
  async function apply() {
    const { revisionNo, hasUnsaved, levelOnlyUnsaved } = useWiStore.getState()
    if (hasUnsaved()) { setMsg({ kind: 'warn', text: t(levelOnlyUnsaved() ? 'workbench.drafts.saveFirstLevel' : 'workbench.drafts.saveFirst') }); return }
    if (revisionNo == null || !computedAt) { setMsg({ kind: 'warn', text: t('workbench.distance.suggest.recompute') }); return }
    setMsg(null); setFlags({})
    try {
      const out = await m.apply.mutateAsync({ base_revision: revisionNo, computed_at: computedAt, wi_row_ids: [...picked] })
      setMsg({ kind: 'ok', text: t('workbench.distance.applied', { count: picked.size, rev: out.revision_no ?? '?' }) })
      setPicked(new Set())
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null
      const d = errDetail(e)
      if (code === 'DISTANCE_NOT_APPLICABLE' && Array.isArray(d.rows)) {
        const f: Record<string, string> = {}
        for (const r of d.rows as Array<{ wi_row_id: string; reason: string }>) f[r.wi_row_id] = r.reason
        setFlags(f)
      } else if (code === 'DISTANCE_SUGGESTION_CHANGED' && Array.isArray(d.wi_row_ids)) {
        setFlags(Object.fromEntries((d.wi_row_ids as string[]).map(id => [id, 'suggestion_changed'])))
      }
      setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) })
    }
  }
  /** 只在表上改，按「儲存」才寫回（W4：存檔只帶改過的列的距離狀態）。無距離＝距離一律 0：工時由後端重算，算不出來就不標。
   * 無距離改標「手動」：保留 0，不還原（和抽屜一樣；裁決前標的舊列也是先清 0）。 */
  async function mark(row: Row, status: 'manual' | 'not_applicable') {
    setMsg(null)
    let next: Partial<Row> = {}
    const zeroed = zeroPayloadDistance(row.payload)
    if ((status === 'not_applicable' || row.distanceStatus === 'not_applicable') && !sameCycle(zeroed, row.payload)) {
      try {
        const { total_tmu } = await calc.mutateAsync({ ...zeroed, rule_set_code: (row.payload as { rule_set_code?: string }).rule_set_code ?? active.data?.code })
        next = { payload: zeroed, tmu: total_tmu, clearedDistance: { ...row.clearedDistance, ...clearedDistances(distancesOf(row.payload), {}) } }
      } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
      // 等後端算的時候這一列又被改過（內容或狀態）：不蓋掉，請人再按一次
      const now = useWiStore.getState()
      if (now.writing[ws] || now.rows.find(r => r.id === row.id) !== row) {
        setMsg({ kind: 'err', text: t('workbench.drawer.changedMeanwhile') })
        return
      }
    }
    updateRows(r => {
      if (r.id !== row.id) return r
      const out = { ...r, ...next, distanceStatus: status, distanceStatusChanged: true }
      return { ...out, seconds: out.tmu * out.freq * TMU_SEC }
    })
  }

  return (
    <div className="space-y-2" data-testid="suggestions-block">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium text-sm">{t('workbench.distance.suggest.title')}</h3>
        {computedAt && <span className="text-xs text-slate-500">{t('workbench.distance.suggest.computedAt', { at: new Date(computedAt).toLocaleString() })}</span>}
        {editable && (
          <>
            <button type="button" className="ml-auto text-xs px-2 py-1 border rounded disabled:opacity-40" data-testid="distance-compute"
              disabled={m.compute.isPending} onClick={compute}>
              {m.compute.isPending ? t('workbench.distance.suggest.computing') : t('workbench.distance.suggest.compute')}
            </button>
            <button type="button" className="text-xs px-2 py-1 bg-emerald-600 text-white rounded disabled:opacity-40" data-testid="distance-apply"
              disabled={picked.size === 0 || m.apply.isPending} onClick={() => void useWiStore.getState().runWrite(ws, apply)}>
              {t('workbench.distance.suggest.apply', { count: picked.size })}
            </button>
          </>
        )}
      </div>
      <p className="text-xs text-slate-500">{t('workbench.distance.suggest.hint')}</p>
      <MsgLine msg={msg} id="distance-msg" />
      <table className="text-sm w-full">
        <thead>
          <tr className="text-left text-xs text-slate-500">
            <th />{/* 勾選 */}<th>{t('workbench.distance.suggest.seq')}</th><th>{t('workbench.distance.suggest.row')}</th>
            {SLOT_ORDER.map(([s]) => <th key={s}>{t(`workbench.distance.slot.${s}`)}</th>)}
            <th>{t('workbench.distance.suggest.status')}</th><th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const sm = byRow.get(r.id)
            const ok = applicable(r.id)
            const noDistanceOk = canMarkNoDistance({ seq: r.seq, to: r.nv.to })
            // 標了無距離但缺「到哪裡」：後端視為未標，這裡照舊給建議並顯示「待補目的地」
            const naInvalid = r.distanceStatus === 'not_applicable' && !noDistanceOk
            return (
              <tr key={r.id} ref={focus.includes(r.id) ? focusRef : undefined}
                className={`border-t ${flags[r.id] ? 'bg-red-50' : focus.includes(r.id) ? 'bg-amber-50 ring-2 ring-amber-400' : ''}`}
                data-testid="distance-row" data-flag={flags[r.id]} data-focus={focus.includes(r.id) || undefined}>
                <td>
                  {editable && ok && (r.distanceStatus !== 'not_applicable' || naInvalid) && (
                    <input type="checkbox" checked={picked.has(r.id)} data-testid="distance-pick"
                      onChange={() => setPicked(p => { const n = new Set(p); if (n.has(r.id)) n.delete(r.id); else n.add(r.id); return n })} />
                  )}
                </td>
                {/* 存檔時 seq_no＝畫面順序 i+1（savePayload），所以與核准錯誤列出的 #seq_no 一致 */}
                <td className="text-xs text-slate-400">{i + 1}</td>
                <td className="text-xs max-w-[16rem] truncate">{rowNarr(r)}</td>
                {SLOT_ORDER.map(xs => <SuggestionCell key={xs[0]} s={xs.map(x => sm?.get(x)).find(Boolean)} />)}
                <td className="text-xs" data-testid="distance-status">
                  {naInvalid
                    ? <span className="text-red-600" data-testid="distance-to-missing">{t('workbench.distance.status.toMissing')}</span>
                    : r.distanceStatus ? t(`workbench.distance.status.${r.distanceStatus}`) : <span className="text-red-600">{t('workbench.distance.status.none')}</span>}
                  {r.distanceStatusChanged && <span className="ml-1 text-amber-700">{t('workbench.distance.status.unsaved')}</span>}
                  {(r.distanceStatus === 'not_applicable' || r.distanceStatus === 'manual')
                    && <ClearedNote cleared={clearedDistances(r.clearedDistance, distancesOf(r.payload))} />}
                  {flags[r.id] && <div className="text-red-600">{t(dynKey(i18n, 'workbench.distance.reason', flags[r.id]))}</div>}
                </td>
                <td className="text-right whitespace-nowrap">
                  {editable && (
                    <>
                      <button type="button" className="text-xs px-1.5 border rounded mr-1 disabled:opacity-40" data-testid="distance-mark-na"
                        disabled={!noDistanceOk || calc.isPending}
                        title={noDistanceOk ? t('workbench.distance.mark.notApplicableTitle') : t('workbench.distance.mark.needTo')}
                        onClick={() => void mark(r, 'not_applicable')}>{t('workbench.distance.mark.notApplicable')}</button>
                      <button type="button" className="text-xs px-1.5 border rounded disabled:opacity-40" data-testid="distance-mark-manual" disabled={calc.isPending}
                        onClick={() => void mark(r, 'manual')}>{t('workbench.distance.mark.manual')}</button>
                    </>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

