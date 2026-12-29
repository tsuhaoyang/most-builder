// 草稿列的右側抽屜（ADR-041 §2.2，F3）：在抽屜裡改一列草稿，套用＝PATCH（回到待確認）。
// 內容分頁：動作語句（原文）、交錯句型列（含 MI 語句預覽、使用手、頻率、TMU）、作業名稱、距離狀態。
// 「處理紀錄」分頁列出這一列的歷史。上一列／下一列直接切換；有未套用的修改時先問。
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useActiveRuleSet } from '../../../shared/api/useActiveRuleSet'
import { useRuleSetOptions, useVocab } from '../api'
import { buildPayload, defaultCycle, payloadToState, type CycleState } from '../cycle'
import { usePatchDraft, useDrafts, type WiDraft, type WiDraftContent } from '../drafts/api'
import { useReviewRow, useWorkRows } from '../drafts/workRowsApi'
import { canMarkNoDistance, contentOf, editorContent, editorWouldSimplify } from '../drafts/logic'
import { CycleEditor } from '../editor/CycleEditor'
import { RowDrawer } from './RowDrawer'
import { SourceText } from './SourceText'
import { RowHistory, rowEventsKey } from './RowHistory'

type DistanceChoice = '' | 'manual' | 'not_applicable' | 'confirmed'

function stateOf(d: WiDraft): CycleState {
  const c: WiDraftContent = contentOf(d)
  const loaded = payloadToState((c.cycle ?? {}) as Record<string, unknown>)
  return {
    ...loaded,
    handCode: c.hand ?? 'RH',
    freq: c.frequency ?? 1,
    nv: { ...loaded.nv, obj: c.object_vocab_id ?? '', from: c.from_vocab_id ?? '', to: c.to_vocab_id ?? '',
      component: c.component_vocab_id ?? '' },
  }
}

/** 抽屜內容 → 要送出的草稿內容（手填與抽屜同一套轉換；沒動格位就原封保留草稿的 cycle）。 */
function contentFor(cur: CycleState, wiGroup: string, distance: DistanceChoice, base: WiDraftContent,
  roundTrip: unknown, ruleSetCode: string): WiDraftContent {
  const c = editorContent({ cycle: buildPayload(cur, ruleSetCode), handCode: cur.handCode, freq: cur.freq, nv: cur.nv,
    wiGroup, base, baseRoundTrip: roundTrip })
  return { ...c, distance_status: (distance || null) as WiDraftContent['distance_status'] }
}

export interface DraftDrawerProps {
  worksheetId: string
  /** 可切換的草稿 id（畫面上的順序） */
  order: string[]
  draftId: string
  editable: boolean
  onNavigate: (id: string) => void
  onClose: () => void
  /** 有沒有未套用的修改（從表上點別列「編輯」時，呼叫端據此先問） */
  onDirtyChange?: (dirty: boolean) => void
}

export function DraftDrawer({ worksheetId, order, draftId, editable, onNavigate, onClose, onDirtyChange }: DraftDrawerProps) {
  const { t, i18n } = useTranslation()
  const active = useActiveRuleSet()
  const { data: opts } = useRuleSetOptions(active.data?.code)
  const { data: vocab = [] } = useVocab()
  const { data } = useDrafts(worksheetId, editable)
  const patch = usePatchDraft(worksheetId)
  const review = useReviewRow(worksheetId)
  const { data: workRows } = useWorkRows(worksheetId, editable)
  const qc = useQueryClient()
  const draft = useMemo(() => (data?.items ?? []).find(d => d.id === draftId) ?? null, [data, draftId])

  const [cur, setCur] = useState<CycleState>(defaultCycle())
  const [roundTrip, setRoundTrip] = useState<unknown>(undefined)
  const [wiGroup, setWiGroup] = useState('')
  const [distance, setDistance] = useState<DistanceChoice>('')
  const [tmu, setTmu] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ text: string; kind: 'ok' | 'err' } | null>(null)
  const [loadedId, setLoadedId] = useState<string | null>(null)
  // 剛載入時的內容（同一套轉換算出來）：拿來判斷「有沒有改」，不受欄位順序與空值正規化影響
  const [baseline, setBaseline] = useState<string | null>(null)
  const [msgFor, setMsgFor] = useState<string | null>(null)

  // 換列（或第一次拿到資料）時才載入；同一列資料重讀不蓋掉使用者正在改的內容
  useEffect(() => {
    if (!draft || !opts || loadedId === draft.id) return
    const s = stateOf(draft)
    const c = contentOf(draft)
    const rt = buildPayload(s, opts.code)
    const dist = (c.distance_status ?? '') as DistanceChoice
    setCur(s)
    setTmu(null)  // 等這一列的試算回來才能套用
    setRoundTrip(rt)
    setWiGroup(c.wi_group ?? '')
    setDistance(dist)
    setBaseline(JSON.stringify(contentFor(s, c.wi_group ?? '', dist, c, rt, opts.code)))
    if (msgFor !== draft.id) setMsg(null)  // 換列才清訊息；套用後重新載入同一列時保留「已更新」
    setLoadedId(draft.id)
  }, [draft, opts, loadedId, msgFor])

  const base = draft ? contentOf(draft) : null
  const next = useMemo(() => (opts && base ? contentFor(cur, wiGroup, distance, base, roundTrip, opts.code) : null),
    [opts, base, cur, wiGroup, roundTrip, distance])
  const noDistanceOk = canMarkNoDistance({ seq: cur.seq, to: cur.nv.to })
  const dirty = !!next && baseline !== null && JSON.stringify(next) !== baseline
  useEffect(() => { onDirtyChange?.(dirty) }, [dirty, onDirtyChange])

  // 只在畫面上還在、未寫入的列之間切換（點開後才被刪掉或寫入的跳過）
  const existing = new Set((data?.items ?? []).filter(d => d.status !== 'committed').map(d => d.id))
  const live = order.filter(id => existing.has(id) || id === draftId)
  const idx = live.indexOf(draftId)
  const go = (id: string | undefined) => {
    if (!id) return
    if (dirty && !window.confirm(t('workbench.drawer.discardConfirm'))) return
    onNavigate(id)
  }
  const close = () => {
    if (dirty && !window.confirm(t('workbench.drawer.discardConfirm'))) return
    onClose()
  }
  async function apply() {
    if (!next || !draft) return
    setMsg(null)
    try {
      await patch.mutateAsync({ id: draft.id, content: next })
      setMsgFor(draft.id)
      setMsg({ text: t('workbench.drafts.updated'), kind: 'ok' })
      qc.invalidateQueries({ queryKey: rowEventsKey(worksheetId, draft.id) })
      setLoadedId(null)  // 以後端回來的內容重新載入
    } catch (e) {
      setMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  // 這一列還有「不認得的代碼」要人核對（看過沒問題可以直接按已核對，不必改內容）
  const needsReview = !!workRows?.items.find(r => r.id === draftId)?.issues.some(i => i.code === 'ai_unknown_code')
  async function markReviewed() {
    if (!draft) return
    setMsg(null)
    try {
      await review.mutateAsync(draft.id)
      setMsgFor(draft.id)
      setMsg({ text: t('workbench.drawer.reviewed'), kind: 'ok' })
    } catch (e) {
      setMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  const title = t('workbench.drawer.titleDraft', { n: idx >= 0 ? idx + 1 : '?' })
  if (data && !draft) {
    // 抽屜開著時這列被刪掉或已寫入工時表
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500" data-testid="drawer-gone">{t('workbench.drawer.gone')}</p> }]} />
  }
  if (!draft || !opts) {
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500">{t('workbench.drawer.loading')}</p> }]} />
  }
  const committed = draft.status === 'committed'
  const canApply = editable && !committed && tmu != null && dirty && !patch.isPending
  const content = (
    <div className="space-y-3">
      <SourceText text={draft.source_text} rowNo={draft.source_row_no} />
      <div>
        <div className="text-xs text-slate-500">{t('workbench.drawer.original')}</div>
        <div className="text-sm" data-testid="drawer-original">{base?.narrative || '—'}</div>
      </div>
      {editorWouldSimplify(base?.cycle) && (
        <p className="text-xs text-amber-700" data-testid="drawer-simplify">{t('workbench.drafts.editingSimplify')}</p>
      )}
      {needsReview && editable && !committed && (
        <div className="flex flex-wrap items-center gap-2 rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-xs text-amber-800"
          data-testid="drawer-unknown-code">
          <span className="flex-1">{t('workbench.drafts.unknownCode')}</span>
          <button type="button" className="rounded border border-amber-400 bg-white px-2 py-1 disabled:opacity-40"
            disabled={review.isPending} onClick={markReviewed} data-testid="drawer-review">{t('workbench.drawer.reviewButton')}</button>
        </div>
      )}
      <CycleEditor cur={cur} setCur={setCur} opts={opts} vocab={vocab} editable={editable && !committed}
        onTmu={v => setTmu(v)} />
      <div className="flex flex-wrap items-center gap-3 border-t pt-2 text-sm">
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.jobLabel')}</span>
          <input className="w-48 rounded border px-1 py-0.5" value={wiGroup} maxLength={200} disabled={!editable || committed}
            data-testid="drawer-wi-group" onChange={e => setWiGroup(e.target.value)}
            placeholder={t('workbench.wiEditor.jobPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.drawer.distance')}</span>
          <select className="rounded border px-1 py-0.5" value={distance} disabled={!editable || committed}
            data-testid="drawer-distance" onChange={e => setDistance(e.target.value as DistanceChoice)}>
            <option value="">{t('workbench.drawer.distanceNone')}</option>
            {distance === 'confirmed' && <option value="confirmed">{t('workbench.drawer.distanceConfirmed')}</option>}
            <option value="manual">{t('workbench.drawer.distanceManual')}</option>
            <option value="not_applicable" disabled={!noDistanceOk} title={t('workbench.drawer.distanceNotApplicableTitle')}
              data-testid="drawer-distance-na">{t('workbench.drawer.distanceNotApplicable')}</option>
          </select>
        </label>
        {!noDistanceOk && distance === 'not_applicable'
          && <p role="alert" className="basis-full text-xs text-red-600" data-testid="drawer-no-distance-invalid">{t('workbench.drawer.noDistanceInvalid')}</p>}
        {!noDistanceOk && distance !== 'not_applicable'
          && <p className="basis-full text-xs text-amber-800" data-testid="drawer-no-distance-blocked">{t('workbench.drawer.noDistanceBlocked')}</p>}
      </div>
      {msg && <p role="status" data-testid="drawer-msg"
        className={`text-xs ${msg.kind === 'ok' ? 'text-emerald-700' : 'text-red-600'}`}>{msg.text}</p>}
    </div>
  )
  return (
    <RowDrawer
      title={title}
      onClose={close}
      onPrev={idx > 0 ? () => go(live[idx - 1]) : undefined}
      onNext={idx >= 0 && idx < live.length - 1 ? () => go(live[idx + 1]) : undefined}
      tabs={[
        { key: 'content', label: t('workbench.drawer.tabContent'), content },
        { key: 'history', label: t('workbench.drawer.tabHistory'),
          content: <RowHistory worksheetId={worksheetId} rowId={draft.id} /> },
      ]}
      footer={<>
        <button type="button" className="rounded border px-3 py-1.5 text-sm" onClick={close}
          data-testid="drawer-cancel">{t('workbench.drawer.cancel')}</button>
        <button type="button" className="rounded bg-blue-600 px-3 py-1.5 text-sm text-white disabled:opacity-40"
          disabled={!canApply} onClick={apply} data-testid="drawer-apply">{t('workbench.drawer.apply')}</button>
      </>}
    />
  )
}
