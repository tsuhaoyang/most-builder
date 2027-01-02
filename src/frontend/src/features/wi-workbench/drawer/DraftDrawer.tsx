// 草稿列的右側抽屜（ADR-041 §2.2，F3）：在抽屜裡改一列草稿，套用＝PATCH（回到待確認）。
// 內容分頁：動作語句（原文）、交錯句型列（含 MI 語句預覽、使用手、頻率、TMU）、作業名稱、距離狀態。
// 「處理紀錄」分頁列出這一列的歷史。上一列／下一列直接切換；有未套用的修改時先問。
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useLeaveAsk } from '../../../shared/leaveGuard'
import { useActiveRuleSet } from '../../../shared/api/useActiveRuleSet'
import { useRuleSetOptions, useVocab } from '../api'
import { buildPayload, clearedDistances, defaultCycle, distancesOf, payloadToState, zeroDistance, zeroPayloadDistance } from '../cycle'
import { isPatchingDraft, useComputingDistances, usePatchDraft, usePatchingDraft, useDrafts, type WiDraft, type WiDraftContent } from '../drafts/api'
import { useReviewRow, useWorkRows } from '../drafts/workRowsApi'
import { canMarkNoDistance, clearedByMark, contentOf, editorContent, editorWouldSimplify, sameCycle } from '../drafts/logic'
import { frequencyOk } from '../frequency'
import { ClearedNote } from '../distance/ClearedNote'
import { CycleEditor } from '../editor/CycleEditor'
import { RowDrawer } from './RowDrawer'
import { SourceText } from './SourceText'
import { RowHistory, rowEventsKey } from './RowHistory'
import { ConflictNote, useRowForm, type DistanceChoice, type RowForm } from './useRowForm'

const EMPTY = defaultCycle()

/** 草稿 → 抽屜的欄位。 */
function formOf(d: WiDraft): RowForm {
  const c: WiDraftContent = contentOf(d)
  const loaded = payloadToState((c.cycle ?? {}) as Record<string, unknown>)
  return {
    id: d.id, wiGroup: c.wi_group ?? '', distance: (c.distance_status ?? '') as DistanceChoice,
    cur: {
      ...loaded,
      handCode: c.hand ?? '',
      freq: c.frequency ?? 1,
      nv: { ...loaded.nv, obj: c.object_vocab_id ?? '', from: c.from_vocab_id ?? '', to: c.to_vocab_id ?? '',
        component: c.component_vocab_id ?? '' },
    },
  }
}

export interface DraftDrawerProps {
  worksheetId: string
  /** 可切換的草稿 id（畫面上的順序） */
  order: string[]
  draftId: string
  editable: boolean
  onNavigate: (id: string) => void
  onClose: () => void
  /** 送出失敗，但使用者已經換到別列或關掉抽屜：由外層顯示 */
  onApplyFailed: (failure: { id: string; position: string; reason: string }) => void
}

export function DraftDrawer({ worksheetId, order, draftId, editable, onNavigate, onClose, onApplyFailed }: DraftDrawerProps) {
  const { t, i18n } = useTranslation()
  const active = useActiveRuleSet()
  const { data: opts } = useRuleSetOptions(active.data?.code)
  const { data: vocab = [] } = useVocab()
  const { data, isRefetchError, refetch } = useDrafts(worksheetId, editable)
  const patch = usePatchDraft(worksheetId)
  const saving = usePatchingDraft(worksheetId, draftId)
  const review = useReviewRow(worksheetId)
  const { data: workRows } = useWorkRows(worksheetId, editable)
  const qc = useQueryClient()
  const draft = useMemo(() => (data?.items ?? []).find(d => d.id === draftId) ?? null, [data, draftId])

  const latest = useMemo(() => (draft ? formOf(draft) : null), [draft])
  const { form, raw, hidden, distancesSeen, dirty, conflicts, load, setCur, edit, resolve } = useRowForm(latest)
  const cur = form?.cur ?? EMPTY
  const wiGroup = form?.wiGroup ?? ''
  const distance = form?.distance ?? ''
  const computing = useComputingDistances(worksheetId)
  const [tmu, setTmu] = useState<number | null>(null)
  const [calcError, setCalcError] = useState<unknown>(null)
  const [msg, setMsg] = useState<{ text: string; kind: 'ok' | 'err' } | null>(null)
  // 送出的結果只在還停在那一列時顯示；已經換列或關掉抽屜時，失敗要由外層說（送出期間可以離開）
  const position = String(workRows?.items.find(r => r.id === draftId)?.position ?? '?')
  const shown = useRef<string | null>(draftId)
  useEffect(() => { shown.current = draftId; return () => { shown.current = null } }, [draftId])
  const say = (id: string, m: { text: string; kind: 'ok' | 'err' }) => {
    if (shown.current === id) setMsg(m)
    else if (m.kind === 'err') onApplyFailed({ id, position, reason: m.text })
  }
  useEffect(() => { setMsg(null) }, [draftId])

  const base = draft ? contentOf(draft) : null
  const noDistanceOk = canMarkNoDistance({ seq: cur.seq, to: cur.nv.to })
  // 沒動格位就不必等試算（內容原封保留）；動了格位要等這一次的結果，不能用上一次的
  const payload = opts ? buildPayload(cur, opts.code) : null
  const payloadKey = JSON.stringify(payload)
  useEffect(() => { setTmu(null); setCalcError(null) }, [payloadKey])
  // 標「無距離」清成 0 不算改格位：不必等試算，編輯器放不下的內容也不會被簡化
  const noDistance = distance === 'not_applicable'
  const roundTrip = opts && latest ? buildPayload(noDistance || distancesSeen ? zeroDistance(latest.cur) : latest.cur, opts.code) : undefined
  const cleared = payload && (noDistance || distance === 'manual')
    ? clearedDistances({ ...clearedByMark(draft), ...clearedDistances(hidden && opts ? distancesOf(buildPayload(hidden, opts.code)) : null, {}) }, distancesOf(payload)) : {}
  const cycleChanged = !!payload && !sameCycle(payload, roundTrip)
  // 要離開的當下才判斷送出了沒：按「套用」的同一瞬間就離開，畫面還沒更新，不能說成「要放棄」
  const gone = !draft  // 已經刪掉：沒有東西可以套用，不必問
  const ask = useCallback(() => (!dirty || gone ? null
    : t(isPatchingDraft(qc, worksheetId, draftId) ? 'workbench.drawer.leaveSavingConfirm' : 'workbench.drawer.discardConfirm')), [dirty, gone, qc, worksheetId, draftId, t])
  useLeaveAsk(ask, draftId)

  const committed = draft?.status === 'committed'
  const canEdit = editable && !committed
  // 重算距離時（含清單重讀完成前）手上的內容是舊的，先不能套用；重讀失敗也一樣
  const waiting = computing || isRefetchError
  const canApply = canEdit && !saving && (tmu != null || !cycleChanged) && dirty && !conflicts.length && !waiting && frequencyOk(cur.freq)
  const cannotApply = calcError && dirty && cycleChanged ? t('workbench.drawer.calcFailed', { reason: resolveErrorMessage(calcError, i18n) }) : null

  // 只在畫面上還在、未寫入的列之間切換（點開後才被刪掉或寫入的跳過）
  const existing = new Set((data?.items ?? []).filter(d => d.status !== 'committed').map(d => d.id))
  const live = order.filter(id => existing.has(id) || id === draftId)
  const idx = live.indexOf(draftId)
  const mayLeave = () => { const q = ask(); return !q || window.confirm(q) }
  const go = (id: string | undefined) => { if (id && mayLeave()) onNavigate(id) }
  const close = () => { if (mayLeave()) onClose() }
  async function apply() {
    if (!canApply || !draft || !payload || isPatchingDraft(qc, worksheetId, draft.id)) return
    setMsg(null)
    const same = { handCode: cur.handCode, freq: cur.freq, nv: cur.nv, wiGroup }
    // 無距離：送沒清過的內容，由後端清 0 並記下原值；標了又改「手動」：送畫面上的 0
    const content = { ...(noDistance && raw && latest && opts
      ? editorContent({ ...same, cycle: buildPayload(raw, opts.code), base, baseRoundTrip: buildPayload(latest.cur, opts.code) })
      : editorContent({ ...same, cycle: payload, baseRoundTrip: roundTrip,
        base: distancesSeen && base ? { ...base, cycle: zeroPayloadDistance(base.cycle) as WiDraftContent['cycle'] } : base })),
      distance_status: (distance || null) as WiDraftContent['distance_status'] }
    try {
      const saved = formOf(await patch.mutateAsync({ id: draft.id, content, distancesSeen }))
      flushSync(() => {  // 立刻更新畫面：存好之後馬上離開，不會再問「要放棄嗎」
        load(saved)  // 以後端回來的內容重新載入（送出期間欄位鎖住，不會丟掉新的輸入）
        say(draft.id, { text: t('workbench.drafts.updated'), kind: 'ok' })
      })
      qc.invalidateQueries({ queryKey: rowEventsKey(worksheetId, draft.id) })
    } catch (e) {
      say(draft.id, { text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  // 這一列還有「不認得的代碼」要人核對（看過沒問題可以直接按已核對，不必改內容）
  const needsReview = !!workRows?.items.find(r => r.id === draftId)?.issues.some(i => i.code === 'ai_unknown_code')
  async function markReviewed() {
    if (!draft) return
    setMsg(null)
    try {
      await review.mutateAsync(draft.id)
      say(draft.id, { text: t('workbench.drawer.reviewed'), kind: 'ok' })
    } catch (e) {
      say(draft.id, { text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  const title = t('workbench.drawer.titleDraft', { n: position })
  if (data && !draft) {
    // 抽屜開著時這列被刪掉或已寫入工時表
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500" data-testid="drawer-gone">{t('workbench.drawer.gone')}</p> }]} />
  }
  if (!draft || !opts || !form) {
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500">{t('workbench.drawer.loading')}</p> }]} />
  }
  const content = (
    <fieldset className="space-y-3" disabled={saving}>{/* 送出期間鎖住全部欄位，不會丟掉新的輸入 */}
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
      <CycleEditor cur={cur} setCur={setCur} opts={opts} vocab={vocab} editable={canEdit}
        onTmu={(v, _tech, e) => { setTmu(v); setCalcError(e ?? null) }} />
      <div className="flex flex-wrap items-center gap-3 border-t pt-2 text-sm">
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.jobLabel')}</span>
          <input className="w-48 rounded border px-1 py-0.5" value={wiGroup} maxLength={200} disabled={!canEdit}
            data-testid="drawer-wi-group" onChange={e => edit({ wiGroup: e.target.value })}
            placeholder={t('workbench.wiEditor.jobPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.drawer.distance')}</span>
          <select className="rounded border px-1 py-0.5" value={distance} disabled={!canEdit}
            data-testid="drawer-distance" onChange={e => edit({ distance: e.target.value as DistanceChoice })}>
            <option value="">{t('workbench.drawer.distanceNone')}</option>
            {latest?.distance === 'confirmed' && <option value="confirmed">{t('workbench.drawer.distanceConfirmed')}</option>}
            <option value="manual">{t('workbench.drawer.distanceManual')}</option>
            <option value="not_applicable" disabled={!noDistanceOk} title={t('workbench.drawer.distanceNotApplicableTitle')}
              data-testid="drawer-distance-na">{t('workbench.drawer.distanceNotApplicable')}</option>
          </select>
        </label>
        <ClearedNote cleared={cleared} />
        {noDistanceOk && distance === 'not_applicable'
          && <p className="basis-full text-xs text-slate-600" data-testid="drawer-no-distance-zero">{t('workbench.drawer.noDistanceZero')}</p>}
        {!noDistanceOk && distance === 'not_applicable'
          && <p role="alert" className="basis-full text-xs text-red-600" data-testid="drawer-no-distance-invalid">{t('workbench.drawer.noDistanceInvalid')}</p>}
        {!noDistanceOk && distance !== 'not_applicable'
          && <p className="basis-full text-xs text-amber-800" data-testid="drawer-no-distance-blocked">{t('workbench.drawer.noDistanceBlocked')}</p>}
      </div>
      <ConflictNote conflicts={conflicts} resolve={resolve} />
      {waiting && (dirty || !computing) && <p className="text-xs text-amber-700" data-testid="drawer-waiting">
        {t(computing ? 'workbench.drawer.waitCompute' : 'workbench.drawer.waitFailed')}
        {!computing && <button type="button" className="ml-2 rounded border border-amber-400 bg-white px-2 py-0.5" data-testid="drawer-reload"
          onClick={() => void refetch()}>{t('workbench.drafts.reload')}</button>}</p>}
      {cannotApply ? <p role="alert" data-testid="drawer-calc-error" className="text-xs text-red-600">{cannotApply}</p>
        : msg && <p role="status" data-testid="drawer-msg"
        className={`text-xs ${msg.kind === 'ok' ? 'text-emerald-700' : 'text-red-600'}`}>{msg.text}</p>}
    </fieldset>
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
