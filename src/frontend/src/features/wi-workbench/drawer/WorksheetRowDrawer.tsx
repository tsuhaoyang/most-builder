// 已寫入工時表的列的右側抽屜（ADR-041 §2.2，F4c）：在抽屜裡改一列，「套用」只改畫面上的表（未存檔），
// 跟表上直接修改一樣要按「儲存」才落盤；TMU 由後端單一引擎算（試算＋存檔時重算）。
// 內容：交錯句型列（含 MI 語句、使用手、頻率、基礎／有效 TMU、CT）、同動於（SIMO）、作業名稱、距離狀態。
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useActiveRuleSet } from '../../../shared/api/useActiveRuleSet'
import { TMU_SEC } from '../../../shared/config'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useLeaveAsk } from '../../../shared/leaveGuard'
import { useCalculate, useRuleSetOptions, useVocab } from '../api'
import { buildPayload, clearedDistances, defaultCycle, distancesOf, mDistances, payloadToState, putBackDistances, type CycleState, type Distances } from '../cycle'
import { canMarkNoDistance, editorWouldSimplify, sameCycle } from '../drafts/logic'
import { useWorkRows } from '../drafts/workRowsApi'
import { frequencyOk } from '../frequency'
import { ClearedNote } from '../distance/ClearedNote'
import { CycleEditor } from '../editor/CycleEditor'
import { useWiStore, type Row } from '../store'
import { withDistancesOnly } from './distancesOnly'
import { RowDrawer } from './RowDrawer'
import { SourceText } from './SourceText'
import { RowHistory } from './RowHistory'
import { ConflictNote, useRowForm, type DistanceChoice, type RowForm } from './useRowForm'

const EMPTY = defaultCycle()

/** 列的內容（用 `payload`）載入編輯器的樣子。 */
function stateOf(r: Row, payload: unknown): CycleState {
  const loaded = payloadToState((payload ?? {}) as Record<string, unknown>)
  const all = distancesOf(payload).m3
  return { ...loaded, m: all ? { ...loaded.m, distance: all[0], ...(all.length > 1 ? { all } : {}) } : loaded.m,
    handCode: r.handCode, freq: r.freq, simoGroup: r.simoGroup, nv: { ...loaded.nv, ...r.nv } }
}
/** 工時表的列 → 抽屜的欄位。 */
function formOf(r: Row): RowForm {
  const was = r.clearedDistance && stateOf(r, putBackDistances(r.payload, r.clearedDistance))
  const form = { id: r.id, wiGroup: r.wiGroup ?? '', distance: (r.distanceStatus ?? '') as DistanceChoice }
  // 標著「無距離」：欄位底下是清掉之前的值（畫面仍顯示 0），改回未標示就看得到
  return was && r.distanceStatus === 'not_applicable' ? { ...form, cur: was } : { ...form, cur: stateOf(r, r.payload), ...(was ? { was } : {}) }
}
/** 標「無距離」之前的內容 `was` 裡，`now` 已經是 0 的距離。換了 M 動作的那一格不算。 */
function clearedFrom(was: CycleState | null, cur: CycleState, now: Distances): Distances {
  if (!was) return {}
  const a = (k: 'a0' | 'a3' | 'a6') => [was[k].reach, was[k].foot]
  const m3 = was.m.verb === cur.m.verb && mDistances(was.m).length === now.m3?.length ? { m3: mDistances(was.m) } : {}
  return clearedDistances({ a0: a('a0'), a6: a('a6'), ...(cur.seq === 'GM' ? { a3: a('a3') } : m3) }, now)
}

/** 物件與位置有沒有改（逐欄比；缺欄位當空字串：後端讀回的列沒有 `where`，載入編輯器後會補上空值）。 */
function sameNv(a: Row['nv'], b: Row['nv']): boolean {
  return (['obj', 'from', 'to', 'component', 'where'] as const).every(k => (a[k] ?? '') === (b[k] ?? ''))
}

export interface WorksheetRowDrawerProps {
  worksheetId: string
  order: string[]
  rowId: string
  editable: boolean
  onNavigate: (id: string) => void
  onClose: () => void
}

export function WorksheetRowDrawer({ worksheetId, order, rowId, editable, onNavigate, onClose }: WorksheetRowDrawerProps) {
  const { t, i18n } = useTranslation()
  const calc = useCalculate()
  const active = useActiveRuleSet()
  const { data: opts } = useRuleSetOptions(active.data?.code)
  const { data: vocab = [] } = useVocab()
  const rows = useWiStore(s => s.rows)
  const updateRows = useWiStore(s => s.updateRows)
  const row = rows.find(r => r.id === rowId) ?? null

  const latest = useMemo(() => (row ? formOf(row) : null), [row])
  const { form, hidden, dirty, distanceChanged, conflicts, load, setCur, edit, resolve } = useRowForm(latest)
  const cur = form?.cur ?? EMPTY
  const wiGroup = form?.wiGroup ?? ''
  const distance = form?.distance ?? ''
  const { data: workRows } = useWorkRows(worksheetId, editable)
  const [tmu, setTmu] = useState<number | null>(null)
  const [msg, setMsg] = useState<{ text: string; kind: 'ok' | 'err' } | null>(null)
  useEffect(() => { setMsg(null) }, [rowId])
  // 等後端試算時鎖住欄位；這段期間離開這一列（換列、關掉抽屜）就不套用
  const [applying, setApplying] = useState(false)
  const visit = useRef(0)
  const busy = useRef(false)  // 畫面還沒更新前又按一次：不重複送
  useEffect(() => { busy.current = false; setApplying(false); return () => { visit.current += 1 } }, [rowId])

  const noDistanceOk = canMarkNoDistance({ seq: cur.seq, to: cur.nv.to })
  const gone = !row  // 已經刪掉：沒有東西可以套用，不必問
  const leaveAsk = useCallback(() => (dirty && !gone ? t('workbench.drawer.discardConfirm') : null), [dirty, gone, t])
  useLeaveAsk(leaveAsk, rowId)
  // 格位一改，舊的試算就不算數：等這次的結果回來才能套用（防抖期間不會用到上一次的 TMU）
  const payloadKey = opts ? JSON.stringify(buildPayload(cur, opts.code)) : ''
  const [calcError, setCalcError] = useState<unknown>(null)
  useEffect(() => { setTmu(null); setCalcError(null) }, [payloadKey])
  // 沒動格位、或只改了距離：在原本的內容上只換距離（編輯器放不下的內容不會被簡化），工時由後端算；真的改了格位才用編輯器的內容
  const noDistance = distance === 'not_applicable'
  const kept = row ? withDistancesOnly(row.payload, stateOf(row, row.payload), cur) : null
  const unchanged = !!row && !!kept && sameCycle(kept, row.payload)
  const now = distancesOf(kept ?? (opts ? buildPayload(cur, opts.code) : null))
  const marked = noDistance || distance === 'manual'
  const cleared = marked ? clearedFrom(hidden, cur, now) : {}
  const canApply = editable && dirty && !applying && !calc.isPending && (tmu != null || unchanged) && !conflicts.length && frequencyOk(cur.freq)
  const cannotApply = calcError && dirty && !unchanged ? t('workbench.drawer.calcFailed', { reason: resolveErrorMessage(calcError, i18n) }) : null
  const live = useMemo(() => order.filter(id => id === rowId || rows.some(r => r.id === id)), [order, rows, rowId])
  const idx = live.indexOf(rowId)
  const ask = () => { const q = leaveAsk(); return !q || window.confirm(q) }
  const go = (id?: string) => { if (id && ask()) onNavigate(id) }
  const close = () => { if (ask()) onClose() }

  async function apply() {
    if (!row || !opts || !canApply || busy.current) return
    setMsg(null)
    let next = { seq: row.seq, payload: row.payload, tmu: row.tmu }
    if (!kept) next = { seq: cur.seq, payload: buildPayload(cur, opts.code), tmu: tmu! }
    else if (!unchanged) {
      const at = visit.current
      busy.current = true
      setApplying(true)
      try { next = { ...next, payload: kept, tmu: (await calc.mutateAsync({ ...kept, rule_set_code: opts.code })).total_tmu } }
      catch (e) { if (visit.current === at) setMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' }); return }
      finally { if (visit.current === at) { busy.current = false; setApplying(false) } }
      if (visit.current !== at) return
      const now = useWiStore.getState()
      if (now.writing[worksheetId] || now.rows.find(r => r.id === row.id) !== row) {
        setMsg({ text: t('workbench.drawer.changedMeanwhile'), kind: 'err' })
        return
      }
    }
    // 影響敘述的內容（格位、手、頻率、物件與位置）改了：舊的敘述不再對應，存檔時後端重建
    const narrChanged = next.payload !== row.payload || cur.handCode !== row.handCode || cur.freq !== row.freq
      || !sameNv(cur.nv, row.nv)
    const applied: Row = {
      ...row,
      ...next, seconds: next.tmu * cur.freq * TMU_SEC,
      handCode: cur.handCode, freq: cur.freq, simoGroup: cur.simoGroup, nv: { ...cur.nv },
      wiGroup: wiGroup.trim() || null, clearedDistance: Object.keys(cleared).length ? cleared : undefined,
      ...(narrChanged ? { narr: '', narrEn: null } : {}),
      ...(distanceChanged ? { distanceStatus: (distance || null) as Row['distanceStatus'], distanceStatusChanged: true } : {}),
    }
    flushSync(() => {  // 立刻更新畫面：套用好之後馬上離開，不會再問「要放棄嗎」
      updateRows(r => (r.id === row.id ? applied : r))
      load(formOf(applied))  // 存進表裡的格位會正規化（例：清掉 M 動作後距離回到預設）；不重新載入會被當成別處改的衝突
      setMsg({ text: t('workbench.drawer.appliedUnsaved'), kind: 'ok' })
    })
  }

  const title = t('workbench.drawer.titleRow', { n: workRows?.items.find(r => r.id === rowId)?.position ?? (idx >= 0 ? idx + 1 : '?') })
  if (!row || !opts || !form) {
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500" data-testid={row ? undefined : 'drawer-gone'}>
        {row ? t('workbench.drawer.loading') : t('workbench.drawer.goneRow')}</p> }]} />
  }
  const content = (
    <fieldset className="space-y-3" disabled={applying}>
      <SourceText text={row.sourceText} rowNo={row.sourceRowNo} />
      {editorWouldSimplify(row.payload) && (
        <p className="text-xs text-amber-700" data-testid="drawer-simplify">{t('workbench.drafts.editingSimplify')}</p>
      )}
      <CycleEditor cur={cur} setCur={setCur} opts={opts} vocab={vocab} editable={editable} onTmu={(v, _tech, e) => { setTmu(v); setCalcError(e ?? null) }} />
      <div className="flex flex-wrap items-center gap-3 border-t pt-2 text-sm">
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.simoLabel')}</span>
          <input className="w-20 rounded border px-1 py-0.5" value={cur.simoGroup} disabled={!editable}
            data-testid="drawer-simo" onChange={e => setCur(c => ({ ...c, simoGroup: e.target.value }))}
            placeholder={t('workbench.wiEditor.simoPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.jobLabel')}</span>
          <input className="w-48 rounded border px-1 py-0.5" value={wiGroup} maxLength={200} disabled={!editable}
            data-testid="drawer-wi-group" onChange={e => edit({ wiGroup: e.target.value })}
            placeholder={t('workbench.wiEditor.jobPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.drawer.distance')}</span>
          <select className="rounded border px-1 py-0.5" value={distance} disabled={!editable}
            data-testid="drawer-distance" onChange={e => edit({ distance: e.target.value as DistanceChoice })}>
            <option value="">{t('workbench.drawer.distanceNone')}</option>
            {latest?.distance === 'confirmed' && <option value="confirmed">{t('workbench.drawer.distanceConfirmed')}</option>}
            <option value="manual">{t('workbench.drawer.distanceManual')}</option>
            <option value="not_applicable" disabled={!noDistanceOk} title={t('workbench.drawer.distanceNotApplicableTitle')}
              data-testid="drawer-distance-na">{t('workbench.drawer.distanceNotApplicable')}</option>
          </select>
        </label>
        <ClearedNote cleared={cleared} />
        {noDistanceOk && noDistance
          && <p className="basis-full text-xs text-slate-600" data-testid="drawer-no-distance-zero">{t('workbench.drawer.noDistanceZero')}</p>}
        {!noDistanceOk && distance === 'not_applicable'
          && <p role="alert" className="basis-full text-xs text-red-600" data-testid="drawer-no-distance-invalid">{t('workbench.drawer.noDistanceInvalid')}</p>}
        {!noDistanceOk && distance !== 'not_applicable'
          && <p className="basis-full text-xs text-amber-800" data-testid="drawer-no-distance-blocked">{t('workbench.drawer.noDistanceBlocked')}</p>}
      </div>
      <ConflictNote conflicts={conflicts} resolve={resolve} />
      {cannotApply ? <p role="alert" data-testid="drawer-calc-error" className="text-xs text-red-600">{cannotApply}</p>
        : msg && <p role="status" data-testid="drawer-msg" className={`text-xs ${msg.kind === 'ok' ? 'text-amber-700' : 'text-red-600'}`}>{msg.text}</p>}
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
        { key: 'history', label: t('workbench.drawer.tabHistory'), content: <RowHistory worksheetId={worksheetId} rowId={row.id} /> },
      ]}
      footer={<>
        <button type="button" className="rounded border px-3 py-1.5 text-sm" onClick={close} data-testid="drawer-cancel">
          {t('workbench.drawer.cancel')}</button>
        <button type="button" className="rounded bg-blue-600 px-3 py-1.5 text-sm text-white disabled:opacity-40"
          disabled={!canApply} onClick={apply} data-testid="drawer-apply">{t('workbench.drawer.apply')}</button>
      </>}
    />
  )
}
