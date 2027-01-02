// 步驟 4「草稿與工時表」（ADR-041 §2.6，F4b）：未確認的草稿與已寫入的工時表列放在同一張表。
// - 每列：狀態、處理紀錄五格（AI 拆解、對應物件名稱、計算工時、人工修改、確認）、動作、TMU、問題（後端讀取時算的檢查）。
// - 篩選：全部、待處理、未確認、AI 推定、人改過、計算過期。
// - 勾選草稿後批量：刪除、標「此動作無距離」。
// - 「確認全部未確認的列」：確認＋寫入一次做完；有擋下的列時不執行，改成篩出那些列（後端 409 ROWS_BLOCKED）。
// - 「編輯」打開右側抽屜：草稿（F3，套用＝PATCH）；已寫入的列（F4c，套用＝改表上的列，按「儲存」才落盤）。
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '../../../shared/api/client'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { TMU_SEC } from '../../../shared/config'
import { useWorkspace } from '../../../shared/workspace'
import { useEnsureVocab } from '../api'
import { clearedDistances, distancesOf } from '../cycle'
import { ClearedNote } from '../distance/ClearedNote'
import { dynKey } from '../distance/DistancePanel'
import { subtotalTmu, sumTmu } from '../frequency'
import { pendingDrawer } from '../../../shared/leaveGuard'
import { useWiStore } from '../store'
import { useRowNarr } from '../useRowNarr'
import { useDeleteDraft, useDrafts, useComputingDistances, usePatchDraft, usePatchingDraft, type WiDraft } from './api'
import {
  adoptRepeatContent, canMarkNoDistance, clearedByMark, contentOf, pickMissingHint, decimal, frequencyContent, needsLook, objectCountHint, repeatSuggestionHint, replacedFrequency, draftAsRow, draftNoDistanceInput, groupBlocked, groupWorkRows, isAiReviewRow, isBlockedRow, isChangedAfterCompute, isNeverComputed, isTodoRow, kindMismatches, pruneBlockedGroups,
  HAND_HINTS, nameFragments, noteKeys, parseIssues, parsedIncomplete, quantityChangedTo, quantityNote, semanticMismatchCodes, visibleIssues, wiGroupTruncated, type BlockedGroup, type ObjectCountHint,
} from './logic'
import { useAdoptObjectCount, useConfirmAll, useDismissHint, useWorkRows, workRowsKey, type DismissableHint, type ObjectCountPlan, type WorkRow } from './workRowsApi'
import { rereadWorksheet } from '../useSaveWorkspace'

type Filter = 'all' | 'todo' | 'review' | 'unconfirmed' | 'edited' | 'stale' | 'blocked'
const FILTERS: Filter[] = ['all', 'todo', 'review', 'unconfirmed', 'edited', 'stale']
const DOT_STAGES = ['parse', 'link', 'compute', 'human_edit', 'confirm'] as const
const SEVERITY_CLS: Record<string, string> = {
  block: 'bg-red-50 text-red-700 border-red-200',
  auto: 'bg-sky-50 text-sky-700 border-sky-200',
  hint: 'bg-violet-50 text-violet-700 border-violet-200',
}
const DOT_CLS: Record<string, string> = {
  done: 'bg-emerald-500', failed: 'bg-red-500', degraded: 'bg-amber-400', stale: 'bg-yellow-300', skipped: 'bg-slate-300',
}

/** 問題標籤的文字鍵。「距離」分三種：沒有「到哪裡」（ADR-043 D4）、距離有值只是狀態沒標、真的缺距離。 */
const issueKey = (i: WorkRow['issues'][number]): string => (i.code !== 'distance_missing' ? i.code
  : i.field === 'to_vocab_id' ? 'distance_missing_to'
  : (i.detail as { reason?: unknown } | null | undefined)?.reason === 'not_marked' ? 'distance_not_marked' : i.code)

/** 409 指到的列：ROWS_BLOCKED 的 rows[].row_id、DRAFT_STALE 的 drafts[].draft_id；`total` 是後端回報的總數（列表最多 200 筆）。 */
function flaggedRows(e: unknown): { ids: string[]; total: number; code: string | null; groups: BlockedGroup[] } {
  if (!(e instanceof ApiError)) return { ids: [], total: 0, code: null, groups: [] }
  const det = ((e.detail as { detail?: Record<string, unknown> } | null)?.detail ?? {}) as {
    rows?: unknown; drafts?: unknown; blocked_count?: unknown; stale_count?: unknown
  }
  const pick = (xs: unknown, key: string) => (Array.isArray(xs) ? xs : [])
    .map(x => (x as Record<string, unknown>)[key]).filter((x): x is string => typeof x === 'string')
  const ids = e.code === 'ROWS_BLOCKED' ? pick(det.rows, 'row_id') : e.code === 'DRAFT_STALE' ? pick(det.drafts, 'draft_id') : []
  const total = typeof det.blocked_count === 'number' ? det.blocked_count
    : typeof det.stale_count === 'number' ? det.stale_count : ids.length
  const groups = e.code === 'ROWS_BLOCKED' && Array.isArray(det.rows) ? groupBlocked(det.rows as Array<{ row_id?: unknown; codes?: unknown }>) : []
  return { ids, total, code: e.code ?? null, groups }
}

function matches(f: Filter, r: WorkRow, blocked: Set<string>): boolean {
  switch (f) {
    // 待處理＝有擋下的問題、草稿被退回（stale_reason），或有「建議看一下」提示的列；系統會自動處理的「要重算」不算。
    // 頂端「待處理 N」只數草稿的檢查結果（不含只有 stale_reason 的草稿與已寫入的列），所以這裡可能比較多；確認全部也不看 stale_reason
    case 'todo': return isTodoRow(r)
    // 建議看一下（ADR-049 D6、2026-12-31 追記）：只提示、不擋確認（但算進「待處理」，ADR-041 追記 2026-12-30）
    case 'review': return isAiReviewRow(r)
    case 'unconfirmed': return r.kind === 'draft'
    case 'edited': return 'human_edit' in r.stages
    case 'stale': return r.issues.some(isChangedAfterCompute)
    case 'blocked': return blocked.has(r.id)
    default: return true
  }
}

export function WorkTable({ worksheetId, editable, editingId, onEdit, onEditRow, onCloseEdit, onCommitted }: {
  worksheetId: string
  editable: boolean
  editingId: string | null
  onEdit: (d: WiDraft, order: string[]) => void
  onEditRow: (rowId: string, order: string[]) => void
  /** 刪掉正在抽屜編輯的列時，關掉抽屜 */
  onCloseEdit: () => void
  /** 抽屜裡有沒套用的修改時要問的話；沒有就是 null */
  onCommitted: () => void
}) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const rowNarr = useRowNarr()
  const setStep = useWorkspace(s => s.setWorksheetStep)
  const wr = useWorkRows(worksheetId, editable)
  const drafts = useDrafts(worksheetId, editable)
  const wiRows = useWiStore(s => s.rows)
  const del = useDeleteDraft(worksheetId)
  const patch = usePatchDraft(worksheetId)
  const patching = usePatchingDraft(worksheetId)  // 含抽屜送出、還沒回來的（抽屜關掉也算）
  const computing = useComputingDistances(worksheetId)
  const dismiss = useDismissHint(worksheetId)
  const adoptCount = useAdoptObjectCount(worksheetId)
  const confirmAll = useConfirmAll(worksheetId)
  const [filter, setFilter] = useState<Filter>('all')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [blockedAllRaw, setBlockedAll] = useState<Set<string>>(new Set())
  // 上次「確認全部」被擋下的原因摘要（依問題碼分組）；focus＝只篩出某一組
  const [blockedGroupsRaw, setBlockedGroups] = useState<BlockedGroup[]>([])
  const [focus, setFocus] = useState<string | null>(null)
  // 摘要跟著重新載入的列走：問題已解掉（不再擋下、或列已不在）的從摘要拿掉，都沒了就整個清掉
  const rowsNow = wr.data?.items
  const blockedGroups = useMemo(
    () => (rowsNow ? pruneBlockedGroups(blockedGroupsRaw, rowsNow) : blockedGroupsRaw), [blockedGroupsRaw, rowsNow])
  const blockedAll = useMemo(() => {
    if (!rowsNow) return blockedAllRaw
    const byId = new Map(rowsNow.map(r => [r.id, r]))
    const grouped = new Set(blockedGroups.flatMap(g => g.ids))
    return new Set([...blockedAllRaw].filter(id => { const r = byId.get(id); return !!r && (isBlockedRow(r) || grouped.has(id)) }))
  }, [blockedAllRaw, blockedGroups, rowsNow])
  useEffect(() => {
    if (blockedAllRaw.size && !blockedAll.size) { setBlockedAll(new Set()); setBlockedGroups([]); setFocus(null); if (filter === 'blocked') setFilter('all') }
    else if (focus && !blockedGroups.some(g => g.code === focus)) setFocus(null)
  }, [blockedAllRaw, blockedAll, blockedGroups, focus, filter])
  const blocked = useMemo(() => {
    const g = focus ? blockedGroups.find(x => x.code === focus) : null
    return g ? new Set(g.ids) : blockedAll
  }, [blockedAll, blockedGroups, focus])
  const setBlocked = (ids: Set<string>) => { setBlockedAll(ids); if (!ids.size) { setBlockedGroups([]); setFocus(null) } }
  // 剛從表上移除、還沒存檔的列：後端清單還有它，畫面先藏起來；表重新載入後它回到 store 就不再藏
  const [removed, setRemoved] = useState<Set<string>>(new Set())
  const [msg, setMsg] = useState<{ text: string; kind: 'ok' | 'err' | 'warn' } | null>(null)
  // 收起的組（分組鍵）；預設全部展開
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const dirty = useWiStore(s => s.dirty)
  // 存檔後（store 回到乾淨）或清單重新載入且沒有未存修改時，清掉暫時隱藏的名單
  useEffect(() => { if (!dirty) setRemoved(p => (p.size ? new Set() : p)) }, [dirty, wr.data])

  const draftById = useMemo(() => new Map((drafts.data?.items ?? []).map(d => [d.id, d])), [drafts.data])
  const wiById = useMemo(() => new Map(wiRows.map(r => [r.id, r])), [wiRows])
  // 草稿用到、詞彙清單沒有的候選物件：重讀一次詞彙，預覽句才有名字（BL-ENG-27）
  const vocabIds = useMemo(() => (drafts.data?.items ?? []).flatMap(d => {
    const c = d.content as Record<string, unknown>
    return ['object_vocab_id', 'from_vocab_id', 'to_vocab_id', 'component_vocab_id', 'tool_vocab_id'].map(k => c?.[k] as string | null)
  }), [drafts.data])
  useEnsureVocab(vocabIds)

  if (!editable) return null
  if (wr.isLoading || drafts.isLoading) return <div className="text-sm text-slate-500">{t('workbench.drafts.loading')}</div>
  if (wr.error && !wr.data) return <div className="text-sm text-red-600">{resolveErrorMessage(wr.error, i18n)}</div>

  const items = (Array.isArray(wr.data?.items) ? wr.data!.items : [])
    .filter(r => !(r.kind === 'row' && removed.has(r.id) && !wiById.has(r.id)))
  const summary = wr.data?.summary
  const visible = items.filter(r => matches(filter, r, blocked))
  const draftOrder = visible.filter(r => r.kind === 'draft').map(r => r.id)
  const rowOrder = visible.filter(r => r.kind === 'row' && wiById.has(r.id)).map(r => r.id)
  const unzoned = new Set(items.flatMap(r => r.issues.filter(i => i.code === 'object_not_zoned')
    .flatMap(i => (((i.detail ?? {}) as { vocab_ids?: string[] }).vocab_ids ?? [])))).size
  // 草稿有位置但從沒算過：確認時系統會自動算，不是「資料改過」，不在每一列掛標籤，只在這裡說一次
  const neverComputed = items.filter(r => r.issues.some(isNeverComputed)).length
  const count = (f: Filter) => items.filter(r => matches(f, r, blocked)).length
  // 清單重讀失敗：手上的內容可能是舊的，先鎖住所有會送出內容的鈕
  const rereadFailed = wr.isRefetchError || drafts.isError
  // 「編輯」只是打開抽屜：自己這裡送出的動作才擋，別列的抽屜還在儲存時照樣可以改（同一列由抽屜自己鎖）
  const editBusy = del.isPending || patch.isPending || confirmAll.isPending || dismiss.isPending || adoptCount.isPending || computing || rereadFailed
  const busy = editBusy || patching
  // 批量只作用在畫面上看得到的列（切了篩選，看不到的勾選不算）
  const visibleIds = new Set(visible.map(r => r.id))
  const pickedDrafts = [...picked].filter(id => draftById.has(id) && visibleIds.has(id))
  // 勾選的草稿裡有「缺距離」的：才把「此動作無距離」鈕突顯出來
  // 能標無距離的勾選列；其餘（缺「到哪裡」的 GM）不標、保持勾選
  const eligible = pickedDrafts.filter(id => canMarkNoDistance(draftNoDistanceInput(draftById.get(id)!)))
  const notEligible = pickedDrafts.length - eligible.length
  const pickedMissing = eligible.some(id => items.find(r => r.id === id)?.issues.some(i => i.code === 'distance_missing'))

  const groups = groupWorkRows(items, visibleIds)
  const multiKeys = groups.filter(g => g.rows.length > 1).map(g => `${g.key}:${g.rows[0].id}`)
  const toggleGroup = (key: string) => setCollapsed(p => { const n = new Set(p); if (n.has(key)) n.delete(key); else n.add(key); return n })

  const toggle = (id: string) => setPicked(p => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n })

  async function batchDelete() {
    if (!pickedDrafts.length || !window.confirm(t('workbench.workRows.deleteConfirm', { count: pickedDrafts.length }))) return
    setMsg(null)
    let done = 0
    try {
      for (const id of pickedDrafts) { await del.mutateAsync(id); done += 1 }
      setPicked(new Set())
      setMsg({ text: t('workbench.workRows.deleted', { count: done }), kind: 'ok' })
    } catch (e) {
      setPicked(new Set(pickedDrafts.slice(done)))
      setMsg({ text: t('workbench.workRows.batchPartial', { done, total: pickedDrafts.length, message: resolveErrorMessage(e, i18n) }), kind: 'err' })
    }
  }

  /** 每列的刪除：草稿＝確認後直接刪（既有 useDeleteDraft）；已寫入的列＝改表上的列（同工時表的刪列，按「儲存」才落盤）。 */
  async function deleteOne(r: WorkRow, narr: string) {
    const label = narr || t('workbench.drafts.noNarr')
    if (r.kind === 'draft') {
      if (!window.confirm(t('workbench.workRows.rowDeleteDraftConfirm', { narr: label }))) return
      setMsg(null)
      try {
        await del.mutateAsync(r.id)
        if (editingId === r.id) onCloseEdit()
        setPicked(p => { const n = new Set(p); n.delete(r.id); return n })
        setMsg({ text: t('workbench.workRows.rowDeleted'), kind: 'ok' })
      } catch (e) { setMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' }) }
      return
    }
    if (!window.confirm(t('workbench.workRows.rowDeleteRowConfirm', { narr: label }))) return
    useWiStore.getState().delRow(r.id)
    if (editingId === r.id) onCloseEdit()
    setRemoved(p => new Set(p).add(r.id))
    setMsg({ text: t('workbench.workRows.rowRemoved'), kind: 'warn' })
  }

  /** 採用提示的建議（ADR-049 A4）＝改草稿內容（算人改過，系統重算工時）：repeat＝「鎖附」那一格重複 N 次、這一句做 1 次；frequency＝這一句做 N 次。 */
  async function adoptHint(d: WiDraft, action: 'repeat' | 'frequency', n: number) {
    setMsg(null)
    const c = contentOf(d)
    try {
      await patch.mutateAsync({ id: d.id, content: action === 'repeat'
        ? adoptRepeatContent(c, { n, slot: 'x4', evidence: '' }) : frequencyContent(c, n) })
    } catch (e) { setMsg({ text: t('workbench.drafts.hintFailed', { message: resolveErrorMessage(e, i18n) }), kind: 'err' }) }
  }

  /** 一列的單次工時、次數、小計。已寫入的列看表上的內容（含未存檔）；合計也用這個，才不會兩邊不同。 */
  const timeOf = (r: WorkRow) => {
    const wi = r.kind === 'row' ? wiById.get(r.id) : undefined
    const once = (wi ? wi.tmu : r.total_tmu) ?? null
    const times = wi ? wi.freq : r.frequency ?? 1
    const simo = !!(wi?.simoGroup ?? '').trim()
    return { once, times, simo, subtotal: subtotalTmu(once, times, wi?.simoGroup) }
  }
  const countAdviceKey = (h: ObjectCountHint) => dynKey(i18n, 'workbench.drafts.countAdvice',
    h.advice === 'confirm' && h.other_object ? 'confirm_other' : h.advice === 'confirm' && (h.rows ?? 1) > 1 ? 'confirm_rows' : !h.screw_fix ? (h.advice === 'choose_fix' && h.n == null ? 'choose_fix_any' : h.advice) : h.advice === 'ask_rows' ? 'ask_rows_fix' : h.advice === 'ask' ? (h.evidence.length ? 'ask_fix' : 'ask_fix_excel') : h.advice)
  const handNames = (r: WorkRow) => {
    const x = (r.issues.find(i => i.code === 'hand_differs')?.detail ?? {}) as { said?: string; hand?: string }
    const name = (v?: string) => t(`workbench.hand.${v === 'LH' || v === 'RH' || v === 'BH' ? v : 'none'}`)
    return { said: name(x.said), hand: name(x.hand) }
  }
  const positionOf = (id: string) => items.find(x => x.id === id)?.position ?? '?'
  const positions = (ids: string[]) => ids.map(positionOf).join(t('workbench.drafts.listSep'))
  /** 同一句裡不會（或沒有）一起改的列與原因；沒有就是 null。 */
  function keptText(plan: ObjectCountPlan, key: 'objectCountKeep' | 'objectCountKept'): string | null {
    return plan.kept.length ? t(`workbench.drafts.${key}`, { list: plan.kept.map(x => t('workbench.drafts.countKeepRow', {
      pos: positionOf(x.row_id), reason: t(dynKey(i18n, 'workbench.drafts.countKeep', x.reason)),
    })).join(t('workbench.drafts.countKeepSep')) }) : null
  }

  /** 採用「這一句做 N 次」：同一句同一物件的列由後端一起改；做完說明改了哪些、哪些沒改與原因。 */
  async function adoptObjectCount(d: WiDraft, plan: ObjectCountPlan) {
    // 抽屜開著其中一列時先擋：抽屜存檔會用打開時的次數蓋回去
    if (editingId && plan.changed.includes(editingId)) {
      setMsg({ text: t('workbench.drafts.objectCountEditing', { pos: positionOf(editingId) }), kind: 'warn' })
      return
    }
    setMsg(null)
    try {
      const out = await adoptCount.mutateAsync({ rowId: d.id, plan })
      const done = t('workbench.drafts.objectCountDone', { count: out.changed.length, list: positions(out.changed), n: out.n })
      const kept = keptText(out, 'objectCountKept')
      setMsg({ text: kept ? `${done} ${kept}` : done, kind: out.kept.some(needsLook) ? 'warn' : 'ok' })
    } catch (e) {
      // 409：別人剛改過、已沒有這個提示，或版本已凍結；清單已重新載入，請再看一次
      if (e instanceof ApiError && e.code === 'CONFLICT') { setMsg({ text: t('workbench.drafts.objectCountStale'), kind: 'err' }); return }
      setMsg({ text: t('workbench.drafts.hintFailed', { message: resolveErrorMessage(e, i18n) }), kind: 'err' })
    }
  }

  /** 略過提示：只記下來，不改內容。 */
  async function dismissHint(d: WiDraft, code: DismissableHint) {
    setMsg(null)
    try {
      await dismiss.mutateAsync({ rowId: d.id, code })
    } catch (e) {
      // 409：這個提示已經不在（別處改過或已寫入）；清單已重新載入
      if (e instanceof ApiError && e.code === 'CONFLICT') { setMsg({ text: t('workbench.drafts.hintGone'), kind: 'warn' }); return }
      setMsg({ text: t('workbench.drafts.hintFailed', { message: resolveErrorMessage(e, i18n) }), kind: 'err' })
    }
  }

  /** 只標符合條件的列（CM 原地動作、或已有「到哪裡」的 GM）；其餘保持勾選並說明（ADR-049 T4）。 */
  async function batchNoDistance() {
    if (!eligible.length) return
    setMsg(null)
    const skipped = new Set(pickedDrafts.filter(id => !eligible.includes(id)))
    let done = 0
    try {
      for (const id of eligible) {
        const d = draftById.get(id)!
        await patch.mutateAsync({ id, content: { ...contentOf(d), distance_status: 'not_applicable' } })
        done += 1
      }
      setPicked(skipped)
      const marked = t('workbench.workRows.markedNoDistance', { count: done })
      setMsg(skipped.size
        ? { text: `${marked} ${t('workbench.workRows.batchNoDistanceBlocked', { count: skipped.size })}`, kind: 'warn' }
        : { text: marked, kind: 'ok' })
    } catch (e) {
      setPicked(new Set([...skipped, ...eligible.slice(done)]))
      setMsg({ text: t('workbench.workRows.batchPartial', { done, total: eligible.length, message: resolveErrorMessage(e, i18n) }), kind: 'err' })
    }
  }

  async function doConfirmAll() {
    const { revisionNo, hasUnsaved, levelOnlyUnsaved } = useWiStore.getState()
    // 寫入後會重新讀回工時表；表上還沒存檔的修改會被蓋掉，所以先擋
    if (hasUnsaved()) { setMsg({ text: t(levelOnlyUnsaved() ? 'workbench.drafts.saveFirstLevel' : 'workbench.drafts.saveFirst'), kind: 'warn' }); return }
    const rev = revisionNo ?? wr.data?.revision_no
    if (rev == null) { setMsg({ text: t('workbench.drafts.noRevision'), kind: 'err' }); return }
    // 抽屜裡改了還沒套用：寫入的會是舊內容，先擋（不默默略過）
    const open = pendingDrawer()
    if (open) { setMsg({ text: t('workbench.workRows.drawerPending', { pos: positionOf(open.rowId) }), kind: 'warn' }); return }
    const unchecked = uncheckedCounts()
    if (unchecked.length && !window.confirm(t('workbench.workRows.countsConfirm', { count: unchecked.length, list: positions(unchecked) }))) return
    setMsg(null)
    setBlocked(new Set())
    if (filter === 'blocked') setFilter('all')  // 上次被擋的篩選不留著（不然成功後表看起來是空的）
    try {
      const out = await confirmAll.mutateAsync(rev)
      // 版號只跟著讀回的內容一起更新：先寫新版號、讀回卻失敗時，下次存檔會把剛寫入的列刪掉
      const reread = rereadWorksheet(qc, worksheetId)
      qc.invalidateQueries({ queryKey: ['versions'] })
      setPicked(new Set())
      setMsg({ text: t('workbench.drafts.committed', { count: out.committed.length, rev: out.revision_no }), kind: 'ok' })
      onCommitted()
      await reread
    } catch (e) {
      const f = flaggedRows(e)
      if (f.ids.length) {
        // 有擋下（或過期退回待確認）的列：不執行，改成篩出那些列（ADR-041 §2.6、ADR-038 D3）
        setBlocked(new Set(f.ids))
        setBlockedGroups(f.groups)
        setFocus(null)
        setFilter('blocked')
        setMsg({ text: f.code === 'DRAFT_STALE' ? resolveErrorMessage(e, i18n) : t('workbench.workRows.blocked', { count: f.total }), kind: 'warn' })
        return
      }
      if (e instanceof ApiError && e.code === 'WORKSHEET_REVISION_CONFLICT') {
        qc.invalidateQueries({ queryKey: ['worksheet', worksheetId] })
        qc.invalidateQueries({ queryKey: workRowsKey(worksheetId) })
        setMsg({ text: t('workbench.workRows.conflict'), kind: 'err' })
        return
      }
      setMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  /** 還沒處理「次數請確認」「鎖附要重複？」的草稿：確認全部前再問一次並列出是哪幾列（2027-01-02 裁決第 5 題）。 */
  const uncheckedCounts = () => items.filter(r => r.kind === 'draft'
    && r.issues.some(i => i.code === 'object_count' || i.code === 'repeat_suggestion')).map(r => r.id)

  const fmt = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'short' })
  const dotTitle = (stage: string, s?: { outcome: string; actor: string; occurred_at: string }) => {
    const stageName = t(dynKey(i18n, 'workbench.drawer.stage', stage))
    if (!s) return t('workbench.workRows.dotNone', { stage: stageName })
    const d = new Date(s.occurred_at)
    return t('workbench.workRows.dotTitle', { stage: stageName, outcome: t(dynKey(i18n, 'workbench.drawer.outcome', s.outcome)),
      when: Number.isNaN(d.getTime()) ? s.occurred_at : fmt.format(d), actor: s.actor })
  }

  const renderRow = (r: WorkRow, single: boolean) => {
    const d = r.kind === 'draft' ? draftById.get(r.id) : undefined
    const wi = r.kind === 'row' ? wiById.get(r.id) : undefined
    const narr = d ? rowNarr(draftAsRow(d)) : wi ? rowNarr(wi) : (r.narrative ?? '')
    const time = timeOf(r)
    const issues = d ? parseIssues(d) : []
    const notes = noteKeys(issues)
    const qty = d ? quantityNote(d) : null
    const qtyNow = d && qty ? quantityChangedTo(d, qty) : null
    const mism = d ? kindMismatches(d) : []
    const repeatHint = d ? repeatSuggestionHint(r.issues) : null
    const countHint = d ? objectCountHint(r.issues) : null
    const countPlan = r.object_count_plan ?? null
    const pickMissing = d ? pickMissingHint(r.issues) : null
    const draftContent = d ? contentOf(d) : null
    const draftCleared = d && draftContent && ['not_applicable', 'manual'].includes(draftContent.distance_status ?? '')
      ? clearedDistances(clearedByMark(d), distancesOf(draftContent.cycle)) : null
    const fragments = d ? nameFragments(r.issues) : []
    const countKept = countPlan ? keptText(countPlan, 'objectCountKeep') : null
    const repeatReplaced = d && repeatHint ? replacedFrequency(contentOf(d), repeatHint.n) : null
    const repeatReset = d && repeatHint ? replacedFrequency(contentOf(d), 1) : null
    return (
      <li key={r.id} data-testid={r.kind === 'draft' ? 'draft-row' : 'work-row'} data-kind={r.kind}
        data-status={r.kind === 'draft' ? r.status : 'written'} data-source={d?.source}
        data-flagged={blockedAll.has(r.id) ? 'true' : undefined}
        className={`px-2 py-1.5 text-sm ${editingId === r.id ? 'bg-blue-50' : ''} ${blockedAll.has(r.id) ? 'ring-2 ring-red-400' : ''}`}>
        <div className="flex flex-wrap items-center gap-2">
          {r.kind === 'draft' && editable
            ? <input type="checkbox" checked={picked.has(r.id)} onChange={() => toggle(r.id)} data-testid="work-pick"
              aria-label={t('workbench.workRows.pick', { n: r.position })} />
            : <span className="w-[13px]" />}
          <span className="w-8 text-right text-xs text-slate-400">{r.position}</span>
          <span className={`text-[11px] px-1.5 rounded ${r.kind === 'row' ? 'bg-slate-200 text-slate-600' : r.status === 'confirmed' ? 'bg-emerald-100 text-emerald-800' : 'bg-white border text-slate-600'}`}>
            {t(`workbench.workRows.status.${r.kind === 'row' ? 'written' : r.status}`)}
          </span>
          <span className="flex gap-0.5" data-testid="work-dots">
            {DOT_STAGES.map(st => {
              const s = r.stages[st]
              return <span key={st} title={dotTitle(st, s)} data-stage={st} data-outcome={s?.outcome ?? 'none'}
                className={`inline-block h-2.5 w-2.5 rounded-full ${s ? DOT_CLS[s.outcome] ?? 'bg-slate-300' : 'bg-slate-200'}`} />
            })}
          </span>
          {d && <span className="text-[11px] px-1.5 rounded bg-slate-100 text-slate-700">{t(`workbench.drafts.source.${d.source}`)}</span>}
          <span className="flex-1 min-w-[12rem]" data-testid="draft-narr">{narr || t('workbench.drafts.noNarr')}</span>
          {/* 單次／次數／小計並列（2027-01-02 裁決第 3 題）；草稿的工時寫入時才由引擎算，先顯示「—」 */}
          <span className="text-xs text-slate-500 text-right" data-testid="work-tmu"
            title={time.subtotal != null ? t('workbench.workRows.tmuTitle', { seconds: (time.subtotal * TMU_SEC).toFixed(2) }) : undefined}>
            {t(time.simo ? 'workbench.workRows.timeSimo' : 'workbench.workRows.time',
              { once: time.once ?? '—', times: Number.isFinite(time.times) ? time.times : '—', subtotal: time.subtotal ?? '—' })}</span>
          {visibleIssues(r.issues).map(i => (
            <span key={i.code} className={`text-[11px] px-1.5 rounded border ${SEVERITY_CLS[i.severity] ?? ''}`}
              data-testid={`work-issue-${i.code}`} data-field={i.field ?? undefined}
              title={t(dynKey(i18n, 'workbench.workRows.issueTip', issueKey(i)))}>
              {t(dynKey(i18n, 'workbench.workRows.issue', issueKey(i)))}</span>
          ))}
          {d && (
            <button type="button" className="text-xs px-2 py-0.5 border rounded" disabled={editBusy}
              data-testid="draft-edit" onClick={() => onEdit(d, draftOrder)}>{t('workbench.drafts.edit')}</button>
          )}
          {wi && (
            <button type="button" className="text-xs px-2 py-0.5 border rounded" disabled={editBusy}
              data-testid="work-edit" onClick={() => onEditRow(wi.id, rowOrder)}>{t('workbench.drafts.edit')}</button>
          )}
          {editable && (d || wi) && (
            <button type="button" className="text-xs px-2 py-0.5 border rounded text-red-600 disabled:opacity-40" disabled={busy}
              data-testid="row-delete" title={t('workbench.workRows.rowDeleteTitle')}
              onClick={() => void deleteOne(r, narr)}>{t('workbench.workRows.rowDelete')}</button>
          )}
        </div>
        {draftCleared && <div className="pl-12"><ClearedNote cleared={draftCleared} /></div>}
        {d && (parsedIncomplete(d) || d.stale_reason || wiGroupTruncated(d) || notes.length > 0 || r.issues.some(i => i.code === 'ai_unknown_code') || isAiReviewRow(r) || qty || mism.length > 0) && (
          <div className="mt-1 space-y-0.5 text-xs pl-12">
            {mism.map(m => (
              <div key={m.role} className="text-amber-700" data-testid="draft-kind-mismatch">
                {t('workbench.drafts.kindMismatch', { text: m.text, role: t(`workbench.substep.role.${m.role}`),
                  kind: t(dynKey(i18n, 'workbench.substep.kind', m.kind)) })}
              </div>
            ))}
            {d.stale_reason && <div className="text-amber-700" data-testid="draft-stale">{t(`workbench.drafts.stale.${d.stale_reason}`)}</div>}
            {parsedIncomplete(d) && <div className="text-red-600" data-testid="draft-incomplete">{t('workbench.drafts.incomplete')}</div>}
            {r.issues.some(i => i.code === 'ai_unknown_code') && (  // 後端讀取時算的檢查：人核對或改過就不再顯示
              <div className="text-amber-700" data-testid="draft-unknown-code">{t('workbench.drafts.unknownCode')}</div>
            )}
            {semanticMismatchCodes(r.issues).map(code => (  // ADR-049 D6：只提示，不擋確認；人改過後端就不再回傳
              <div key={code} className="text-violet-700" data-testid="draft-semantic-mismatch" data-code={code}>
                {i18n.exists(`workbench.drafts.semanticCode.${code}.word`)
                  ? t('workbench.drafts.semanticMismatch', { word: t(`workbench.drafts.semanticCode.${code}.word`), name: t(`workbench.drafts.semanticCode.${code}.name`) })
                  : t('workbench.drafts.semanticMismatchOther', { code })}
              </div>
            ))}
            {r.issues.some(i => i.code === 'ai_possible_duplicate') && (
              <div className="text-violet-700" data-testid="draft-possible-duplicate">{t('workbench.drafts.possibleDuplicate')}</div>
            )}
            {repeatHint && (  // ADR-049 A4：只建議，不自動套用；採用／改成這一句做 N 次＝改內容，略過＝記下來
              <div className="text-violet-700" data-testid="draft-repeat-suggestion" data-n={repeatHint.n}>
                <div>{repeatHint.evidence  // 沒有句中片段＝數量只寫在 Excel
                  ? t('workbench.drafts.repeatSuggestion', { n: repeatHint.n, evidence: repeatHint.evidence })
                  : t('workbench.drafts.repeatSuggestionExcel', { n: repeatHint.n })}</div>
                {editable && (
                  <div className="mt-0.5 flex flex-wrap gap-1">
                    <button type="button" className="px-2 py-0.5 border border-violet-300 rounded bg-violet-50 disabled:opacity-40" disabled={busy}
                      data-testid="repeat-adopt" onClick={() => void adoptHint(d, 'repeat', repeatHint.n)}>
                      {repeatReset !== null
                        ? t('workbench.drafts.repeatAdoptFrom', { m: decimal(repeatReset), n: repeatHint.n })
                        : t('workbench.drafts.repeatAdopt', { n: repeatHint.n })}</button>
                    <button type="button" className="px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                      data-testid="repeat-as-frequency" onClick={() => void adoptHint(d, 'frequency', repeatHint.n)}>
                      {repeatReplaced !== null
                        ? t('workbench.drafts.repeatAsFrequencyFrom', { m: decimal(repeatReplaced), n: repeatHint.n })
                        : t('workbench.drafts.repeatAsFrequency', { n: repeatHint.n })}</button>
                    <button type="button" className="px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                      data-testid="repeat-skip" onClick={() => void dismissHint(d, 'repeat_suggestion')}>
                      {t('workbench.drafts.hintSkip')}</button>
                  </div>
                )}
              </div>
            )}
            {countHint && (  // 這一列的次數可能少算（ADR-049）；要說什麼、能不能採用都由後端決定
              <div className="text-violet-700" data-testid="draft-object-count" data-advice={countHint.advice} data-reason={countHint.reason ?? ''}>
                <div>{t(countAdviceKey(countHint), { n: countHint.n, m: decimal(countHint.frequency), r: countHint.repeat,
                  rows: countHint.rows, total: countHint.total == null ? undefined : decimal(countHint.total),
                  evidence: countHint.evidence.join(t('workbench.drafts.listSep')) })}</div>
                {countHint.reason && (
                  <div className="text-amber-700" data-testid="object-count-no-adopt">
                    {t(dynKey(i18n, 'workbench.drafts.countBlocked', countHint.reason))}</div>
                )}
                {countPlan && countPlan.changed.length + countPlan.kept.length > 1 && (  // 按之前先說會改哪幾列、哪些不改
                  <div data-testid="object-count-plan">
                    <div>{t('workbench.drafts.objectCountWill', { count: countPlan.changed.length, list: positions(countPlan.changed), n: countPlan.n })}</div>
                    {countKept && <div className={countPlan.kept.some(needsLook) ? 'text-amber-700' : 'text-slate-500'}
                      data-testid="object-count-keep">{countKept}</div>}
                  </div>
                )}
                {editable && (
                  <div className="mt-0.5 flex flex-wrap gap-1">
                    {countPlan && (
                      <button type="button" className="px-2 py-0.5 border border-violet-300 rounded bg-violet-50 disabled:opacity-40" disabled={busy}
                        data-testid="object-count-adopt" onClick={() => void adoptObjectCount(d, countPlan)}>
                        {t('workbench.drafts.objectCountAdopt', { n: countPlan.n })}
                        {countPlan.changed.length > 1 && t('workbench.drafts.objectCountAdoptRows', { count: countPlan.changed.length })}</button>
                    )}
                    <button type="button" className="px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                      data-testid="object-count-skip" onClick={() => void dismissHint(d, 'object_count')}>
                      {t('workbench.drafts.hintSkip')}</button>
                  </div>
                )}
              </div>
            )}
            {pickMissing && (  // AI 漏拆了拿的那一列：要新增，不是改次數
              <div className="text-violet-700" data-testid="draft-pick_missing">
                <span>{t('workbench.drafts.pickMissing', { evidence: pickMissing.evidence, n: pickMissing.n,
                  name: pickMissing.name ? t('workbench.drafts.pickMissingName', { name: pickMissing.name }) : t('workbench.drafts.pickMissingIt') })}</span>
                {editable && (
                  <button type="button" className="ml-2 px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                    data-testid="pick_missing-skip" onClick={() => void dismissHint(d, 'pick_missing')}>{t('workbench.drafts.hintSkip')}</button>
                )}
              </div>
            )}
            {r.issues.some(i => i.code === 'multi_pickup') && (
              <div className="text-violet-700" data-testid="draft-multi-pickup">
                <span>{t('workbench.drafts.multiPickup')}</span>
                {editable && (
                  <button type="button" className="ml-2 px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                    data-testid="multi-pickup-skip" onClick={() => void dismissHint(d, 'multi_pickup')}>
                    {t('workbench.drafts.hintSkip')}</button>
                )}
              </div>
            )}
            {HAND_HINTS.map(code => r.issues.some(i => i.code === code) && (
              <div key={code} className="text-violet-700" data-testid={`draft-${code}`}>
                <span>{code === 'hand_unclear' ? t('workbench.drafts.handUnclear') : t('workbench.drafts.handDiffers', handNames(r))}</span>
                {editable && (
                  <button type="button" className="ml-2 px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                    data-testid={`${code}-skip`} onClick={() => void dismissHint(d, code)}>{t('workbench.drafts.hintSkip')}</button>
                )}
              </div>
            ))}
            {fragments.length > 0 && (
              <div className="text-violet-700" data-testid="draft-name_fragment">
                <span>{t('workbench.drafts.nameFragment', { list: fragments.map(([role, text]) => t('workbench.drafts.nameFragmentItem', {
                  role: t(dynKey(i18n, 'workbench.substep.role', role)), text })).join(t('workbench.drafts.listSep')) })}</span>
                {editable && (
                  <button type="button" className="ml-2 px-2 py-0.5 border rounded disabled:opacity-40" disabled={busy}
                    data-testid="name_fragment-skip" onClick={() => void dismissHint(d, 'name_fragment')}>{t('workbench.drafts.hintSkip')}</button>
                )}
              </div>
            )}
            {wiGroupTruncated(d) && <div className="text-slate-500">{t('workbench.drafts.wiGroupTruncated')}</div>}
            {qty && (
              <div className={qty.applied ? 'text-sky-700' : 'text-amber-700'} data-testid="draft-quantity">
                {qty.applied && qtyNow !== null
                  ? t('workbench.drafts.quantity.changed', { n: String(qty.excel), m: decimal(qtyNow) })
                  : qty.applied
                  ? t('workbench.drafts.quantity.applied', { n: String(qty.excel), rule: qty.rule })
                  : t('workbench.drafts.quantity.notApplied', {
                    n: String(qty.excel), rule: qty.rule,
                    reason: i18n.exists(`workbench.drafts.quantity.reason.${qty.reason}`)
                      ? t(`workbench.drafts.quantity.reason.${qty.reason}`) : (qty.reason ?? ''),
                  })}
              </div>
            )}
            {notes.length > 0 && (  // 內部代碼不給人看：已知的轉白話，不認得的歸成「其他備註」
              <div className="text-slate-500" data-testid="draft-issues">
                {t('workbench.drafts.issues', { list: notes.map(k => t(`workbench.drafts.note.${k}`)).join('、') })}
              </div>
            )}
          </div>
        )}
        {single && (
          <div className="mt-0.5 pl-12 text-xs text-slate-500" data-testid="work-row-source">
            {r.source_text
              ? <>{t('workbench.workRows.group.source', { text: r.source_text })}
                {r.source_row_no != null && <span className="ml-2" data-testid="work-row-rowno">{t('workbench.workRows.group.rowNo', { n: r.source_row_no })}</span>}</>
              : t('workbench.workRows.group.noSource')}
          </div>
        )}
      </li>
    )
  }

  return (
    <section className="border rounded-lg p-3 space-y-2 bg-slate-50" data-testid="draft-area">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{t('workbench.workRows.title')}</h3>
        <span className="text-xs text-slate-500" data-testid="draft-counts" title={t('workbench.workRows.todoTip')}>
          {t('workbench.workRows.counts', { written: summary?.written ?? 0, unconfirmed: summary?.unconfirmed ?? 0,
            blocked: (summary?.blocked_rows ?? 0) + (summary?.review_rows ?? 0) })}
        </span>
        <button type="button" data-testid="draft-confirm-all" disabled={busy || !(summary?.unconfirmed)}
          onClick={() => void useWiStore.getState().runWrite(worksheetId, doConfirmAll)}
          className="ml-auto px-3 py-1.5 bg-emerald-600 text-white rounded-lg disabled:opacity-40 text-sm">
          {confirmAll.isPending ? t('workbench.drafts.committing') : t('workbench.workRows.confirmAll', { count: summary?.unconfirmed ?? 0 })}
        </button>
      </div>
      <p className="text-xs text-slate-500">{t('workbench.workRows.hint')}</p>
      <details className="text-xs text-slate-600" data-testid="dots-help">
        <summary className="cursor-pointer select-none underline decoration-dotted">{t('workbench.workRows.dotsHelp.summary')}</summary>
        <div className="mt-1 space-y-1 rounded border bg-white p-2">
          <p>{t('workbench.workRows.dotsHelp.intro')}</p>
          <ol className="list-decimal pl-5">
            {DOT_STAGES.map(st => <li key={st}>{t(`workbench.workRows.dotsHelp.stage.${st}`)}</li>)}
          </ol>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {(['done', 'failed', 'degraded', 'stale', 'skipped'] as const).map(o => (
              <li key={o} className="flex items-center gap-1">
                <span className={`inline-block h-2.5 w-2.5 rounded-full ${DOT_CLS[o]}`} />
                {t(`workbench.workRows.dotsHelp.color.${o}`)}
              </li>
            ))}
          </ul>
        </div>
      </details>
      {rereadFailed && (
        <p role="alert" className="text-xs text-amber-700" data-testid="work-reread-failed">{t('workbench.drawer.waitFailed')}
          <button type="button" className="ml-2 rounded border border-amber-400 bg-white px-2 py-0.5" data-testid="work-reload"
            onClick={() => { void wr.refetch(); void drafts.refetch() }}>{t('workbench.drafts.reload')}</button></p>
      )}
      {neverComputed > 0 && (
        <p className="text-xs text-slate-500" data-testid="work-never-computed">{t('workbench.workRows.neverComputed', { count: neverComputed })}</p>
      )}
      {blockedGroups.length > 0 && (
        <div className="rounded border border-amber-300 bg-amber-50 p-2 text-sm space-y-1" data-testid="blocked-summary">
          <div className="flex items-center gap-2">
            <span className="font-medium text-amber-900">{t('workbench.workRows.blockedSummary.title')}</span>
            <button type="button" className="ml-auto text-xs underline text-slate-600" data-testid="blocked-summary-close"
              onClick={() => setBlocked(new Set())}>{t('workbench.workRows.blockedSummary.close')}</button>
          </div>
          <ul className="space-y-1">
            {blockedGroups.map(g => (
              <li key={g.code} className="flex flex-wrap items-center gap-2" data-testid={`blocked-group-${g.code}`}>
                <span>{t('workbench.workRows.blockedSummary.line', { count: g.ids.length,
                  reason: t(dynKey(i18n, 'workbench.workRows.blockedSummary.reason', g.code)) })}</span>
                <span className="text-xs text-slate-600">{t(dynKey(i18n, 'workbench.workRows.blockedSummary.how', g.code))}</span>
                <button type="button" className="px-2 py-0.5 border rounded bg-white text-xs" data-testid={`blocked-go-${g.code}`}
                  onClick={() => {
                    if (g.code === 'object_not_zoned') { setStep(3); return }
                    setFilter('blocked'); setFocus(g.code)
                  }}>
                  {g.code === 'object_not_zoned' ? t('workbench.workRows.blockedSummary.goZoning') : t('workbench.workRows.blockedSummary.goRows')}
                </button>
              </li>
            ))}
          </ul>
          {focus && (
            <button type="button" className="text-xs underline" data-testid="blocked-focus-clear" onClick={() => setFocus(null)}>
              {t('workbench.workRows.blockedSummary.showAll')}</button>
          )}
        </div>
      )}
      {unzoned > 0 && (
        <p className="text-xs text-amber-700" data-testid="work-unzoned">
          {t('workbench.workRows.unzoned', { count: unzoned })}{' '}
          <button type="button" className="underline" onClick={() => setStep(3)}>{t('workbench.workRows.goZoning')}</button>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-1 text-xs" role="tablist" data-testid="work-filters">
        {[...FILTERS, ...(blockedAll.size ? ['blocked' as const] : [])].map(f => (
          <button key={f} type="button" role="tab" aria-selected={filter === f} data-testid={`work-filter-${f}`}
            onClick={() => setFilter(f)} title={t(`workbench.workRows.filterTip.${f}`)}
            className={`px-2 py-0.5 rounded-full border ${filter === f ? 'bg-slate-800 text-white' : 'bg-white'}`}>
            {t(`workbench.workRows.filter.${f}`)} ({count(f)})
          </button>
        ))}
        {multiKeys.length > 0 && (
          <span className="flex items-center gap-1">
            <button type="button" className="px-2 py-0.5 border rounded bg-white" data-testid="work-expand-all"
              onClick={() => setCollapsed(new Set())}>{t('workbench.workRows.group.expandAll')}</button>
            <button type="button" className="px-2 py-0.5 border rounded bg-white" data-testid="work-collapse-all"
              onClick={() => setCollapsed(new Set(multiKeys))}>{t('workbench.workRows.group.collapseAll')}</button>
          </span>
        )}
        {editable && (
          <span className="ml-auto flex items-center gap-1">
            <span className="text-slate-500">{t('workbench.substep.picked', { count: pickedDrafts.length })}</span>
            <button type="button" data-testid="work-batch-no-distance" data-emphasis={pickedMissing ? 'true' : undefined}
              title={t('workbench.workRows.batchNoDistanceTitle')}
              className={`px-2 py-0.5 border rounded disabled:opacity-40 ${pickedMissing ? 'bg-amber-100 border-amber-500 text-amber-900 font-medium ring-1 ring-amber-400' : ''}`}
              disabled={!eligible.length || busy} onClick={() => void batchNoDistance()}>{t('workbench.workRows.batchNoDistance')}</button>
            <button type="button" className="px-2 py-0.5 border rounded text-red-600 disabled:opacity-40" data-testid="work-batch-delete"
              disabled={!pickedDrafts.length || busy} onClick={() => void batchDelete()}>{t('workbench.workRows.batchDelete')}</button>
          </span>
        )}
      </div>
      <p className="text-xs text-slate-500" data-testid="no-distance-help">{t('workbench.workRows.batchNoDistanceHelp')}</p>
      {notEligible > 0 && (
        <p className="text-xs text-amber-800" data-testid="no-distance-blocked">{t('workbench.workRows.batchNoDistanceBlocked', { count: notEligible })}</p>
      )}
      {msg && (
        <div role="status" data-testid="draft-msg"
          className={`text-sm rounded px-2 py-1 ${msg.kind === 'ok' ? 'bg-emerald-50 text-emerald-800' : msg.kind === 'warn' ? 'bg-amber-50 text-amber-800' : 'bg-red-50 text-red-700'}`}>
          {msg.text}
        </div>
      )}
      {items.length === 0 && <div className="text-sm text-slate-400">{t('workbench.drafts.empty')}</div>}
      <ul className="divide-y bg-white border rounded" data-testid="work-groups">
        {groups.map(g => {
          const multi = g.rows.length > 1
          const ckey = `${g.key}:${g.rows[0].id}`  // 收合鍵含首列 id：同一分組鍵在不連續處分成兩組時不會一起收
          const pending = g.rows.filter(isTodoRow).length
          const hasBlocked = g.rows.some(isBlockedRow)  // 徽章顏色：有被擋下的列＝紅，只有 AI 提示＝琥珀
          const forceOpen = g.rows.some(r => blockedAll.has(r.id))  // 有被擋下的列：強制展開，不讓人收起來看不到
          const isCollapsed = multi && !forceOpen && collapsed.has(ckey)
          const sum = sumTmu(g.rows.map(r => timeOf(r).subtotal))  // 乘次數、SIMO 為 0，和工時表合計同一規則
          const groupDrafts = g.rows.filter(r => r.kind === 'draft').map(r => r.id)
          const allPicked = groupDrafts.length > 0 && groupDrafts.every(id => picked.has(id))
          return (
            <li key={ckey} data-testid="work-group" data-group-key={g.key} data-multi={multi ? 'true' : undefined}
              data-collapsed={isCollapsed ? 'true' : undefined}>
              {multi && (
                <div className="flex flex-wrap items-center gap-2 bg-slate-100 px-2 py-1 text-sm" data-testid="work-group-head">
                  {editable && groupDrafts.length > 0
                    ? <input type="checkbox" checked={allPicked} data-testid="work-group-pick"
                      aria-label={t('workbench.workRows.group.pick')}
                      onChange={() => setPicked(p => {
                        const n = new Set(p)
                        for (const id of groupDrafts) { if (allPicked) n.delete(id); else n.add(id) }
                        return n
                      })} />
                    : <span className="w-[13px]" />}
                  <button type="button" className="w-5 text-slate-600" data-testid="work-group-toggle" aria-expanded={!isCollapsed}
                    title={isCollapsed ? t('workbench.workRows.group.expand') : t('workbench.workRows.group.collapse')}
                    aria-label={isCollapsed ? t('workbench.workRows.group.expand') : t('workbench.workRows.group.collapse')}
                    onClick={() => toggleGroup(ckey)}>{isCollapsed ? '▸' : '▾'}</button>
                  <span className="flex-1 min-w-[12rem] font-medium" data-testid="work-group-source">
                    {g.sourceText ? t('workbench.workRows.group.source', { text: g.sourceText }) : t('workbench.workRows.group.noSource')}
                  </span>
                  {g.sourceRowNo != null && (
                    <span className="text-xs text-slate-500" data-testid="work-group-rowno">{t('workbench.workRows.group.rowNo', { n: g.sourceRowNo })}</span>
                  )}
                  {pending > 0 && (
                    <span className={`text-[11px] px-1.5 rounded border ${hasBlocked ? SEVERITY_CLS.block : 'bg-amber-50 text-amber-800 border-amber-300'}`}
                      data-testid="work-group-pending">
                      {t('workbench.workRows.group.pending', { count: pending })}</span>
                  )}
                  <span className="text-xs text-slate-500" data-testid="work-group-count">{t('workbench.workRows.group.actions', { count: g.rows.length })}</span>
                  <span className="text-xs text-slate-500" data-testid="work-group-total">
                    {sum != null ? t('workbench.workRows.group.total', { tmu: sum, seconds: (sum * TMU_SEC).toFixed(2) })
                      : t('workbench.workRows.group.totalNone')}
                  </span>
                </div>
              )}
              {!isCollapsed && (
                <ul className="divide-y">
                  {g.rows.map(r => renderRow(r, !multi))}
                </ul>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
