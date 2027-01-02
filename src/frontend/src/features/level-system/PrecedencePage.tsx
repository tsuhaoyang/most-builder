// ADR-046：工序關係頁主畫面。三步驟：① 建 group（同站群組）② 建 atomic group（同一個人一口氣做完）③ 拉線（做完才能做）。
// 編輯都在前端（含復原），按「儲存」才送後端：先存表與動作設定（整份存檔），再存線（PUT precedence）。
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../shared/api/client'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { useWiStore, levelSnapshot } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { badFrequencyRows, MAX_FREQUENCY } from '../wi-workbench/frequency'
import { buildSaveBody } from '../wi-workbench/savePayload'
import { useSaveWorkspace } from '../wi-workbench/useSaveWorkspace'
import { useLevelStore } from './store'
import { usePrecedenceStore } from './precedenceStore'
import { putPrecedence, putPrecedenceLayout, useLbReport, usePrecedence } from './api'
import { derive } from './logic'
import {
  addEdge, atomicViolations, fromApi, makeAtomic, makeGroup, removeEdge, removeFromAtomic, removeFromGroup,
  stats, toPutBody, looseKey, leavingHints, atomicQuantityIssues, type PModel, type QtyInfo,
} from './precedenceLogic'
import { buildNotices } from './notices'
import { qtyText } from './qtyText'
import { PrecedenceLeft } from './PrecedenceLeft'
import { PrecedenceCanvas, type Selection } from './PrecedenceCanvas'
import { PrecedencePanel } from './PrecedencePanel'
import { LineView } from './LineView'
import { WritebackPanel } from './WritebackPanel'
import { Notices } from './Notices'
import { ExportPanel } from './ExportPanel'

type View = 'graph' | 'line' | 'export'
interface Toast { text: string; ok: boolean }

export function PrecedencePage({ activeWs, editable: canEdit }: { activeWs: string; editable: boolean }) {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const rows = useWiStore(s => s.rows)
  const loadedWsId = useWiStore(s => s.loadedWsId)
  const revisionNo = useWiStore(s => s.revisionNo)
  const rowNarr = useRowNarr()
  const save = useSaveWorkspace(activeWs)

  const model = usePrecedenceStore(s => s.model)
  const baseline = usePrecedenceStore(s => s.baseline)
  const loadedWs = usePrecedenceStore(s => s.loadedWs)
  // 工序資料還沒載入前不給改：否則載入會蓋掉剛做的修改
  const editable = canEdit && loadedWs === activeWs
  const mode = usePrecedenceStore(s => s.mode)
  const deriveIssue = usePrecedenceStore(s => s.deriveIssue)
  const dropped = usePrecedenceStore(s => s.droppedAtomics)
  const autoGroups = usePrecedenceStore(s => s.autoGroups)
  const layout = usePrecedenceStore(s => s.layout)
  const layoutDirty = usePrecedenceStore(s => s.layoutDirty)
  const undoCount = usePrecedenceStore(s => s.undo.length)
  const problemRows = usePrecedenceStore(s => s.cycle)
  const prec = usePrecedence(activeWs)

  const [view, setView] = useState<View>('graph')
  const [selection, setSelection] = useState<Selection>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [toast, setToast] = useState<Toast | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveErr, setSaveErr] = useState<string | null>(null)
  const [dismissed, setDismissed] = useState<Set<string>>(new Set())
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const loaded = loadedWs === activeWs
  const dirty = loaded && baseline !== '' && usePrecedenceStore.getState().isDirty()
  const orderNow = () => useWiStore.getState().rows.map(r => r.id)
  const rowNo = useMemo(() => new Map(rows.map((r, i) => [r.id, i + 1])), [rows])
  const labelOf = (id: string): string => `#${rowNo.get(id) ?? '?'}`

  const say = useCallback((text: string, ok = false) => {
    setToast({ text, ok })
    if (toastTimer.current) clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), 2800)
  }, [])

  // 載入：同一份且有未存修改（或同一 revision）時不蓋掉本地的編輯
  useEffect(() => {
    const d = prec.data
    if (!d || !rows.length || loadedWsId !== activeWs) return
    const st = usePrecedenceStore.getState()
    if (st.loadedWs === activeWs && (st.isDirty() || (st.loadedRevision ?? 0) >= d.revision_no)) return  // 舊的快取資料（revision 不比現有的新）不能蓋掉剛存的
    const { model: m, droppedAtomics, autoGroups } = fromApi(d, new Set(rows.map(r => r.id)))
    st.load({
      ws: activeWs, revision: d.revision_no, mode: d.mode, deriveIssue: d.derive_issue ?? null,
      model: m, droppedAtomics, autoGroups, layout: d.layout?.cards ?? null, order: rows.map(r => r.id),
    })
    setSelection(null); setPicked(new Set())
  }, [prec.data, rows, loadedWsId, activeWs])

  // 位置：拖完 debounce 後存（不 bump revision）
  useEffect(() => {
    if (!editable || !loaded || !layoutDirty) return
    const h = setTimeout(() => {
      const sent = usePrecedenceStore.getState().layout
      // 失敗時不動 layoutDirty（維持未存，下次再存）；成功時只有送出的位置還是現在的位置才清掉
      putPrecedenceLayout(activeWs, sent).then(() => usePrecedenceStore.getState().markLayoutSaved(sent)).catch(() => { /* 維持未存 */ })
    }, 500)
    return () => clearTimeout(h)
  }, [layout, layoutDirty, editable, loaded, activeWs])

  // 位置還沒存就離開（切步驟、關頁、重新整理）：立刻補存，不然下次載入會缺位置、退回自動排版（方塊被排到很遠的地方）
  useEffect(() => {
    const flush = (keepalive: boolean) => {
      const st = usePrecedenceStore.getState()
      if (!st.layoutDirty || st.loadedWs !== activeWs || !canEdit) return
      const sent = st.layout
      putPrecedenceLayout(activeWs, sent, { keepalive }).then(() => usePrecedenceStore.getState().markLayoutSaved(sent)).catch(() => { /* 維持未存 */ })
    }
    const onHide = () => flush(true)
    window.addEventListener('pagehide', onHide)
    return () => { window.removeEventListener('pagehide', onHide); flush(false) }
  }, [activeWs, canEdit])

  // 有未存修改時關閉／重新整理分頁要提醒（頁內切換由 WorksheetPage 的 unsaved 確認處理）
  useEffect(() => {
    if (!dirty) return
    const h = (e: BeforeUnloadEvent) => { e.preventDefault() }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [dirty])

  // ── 編輯動作 ──
  const edit = useCallback((fn: (m: PModel) => PModel, hints?: Record<string, { x: number; y: number }>) => {
    if (!editable) return
    usePrecedenceStore.getState().edit(fn, orderNow(), hints)
  }, [editable])

  const connect = useCallback((pred: string, row: string) => {
    if (!editable) return
    const m = usePrecedenceStore.getState().model
    const res = addEdge(m, pred, row)
    if (!res.ok) {
      say(res.reason === 'dup' ? t('levelSystem.prec.msg.dup')
        : res.reason === 'self' ? t('levelSystem.prec.msg.self')
        : t('levelSystem.prec.msg.cycle', { a: labelOf(pred), b: labelOf(row) }))
      return
    }
    usePrecedenceStore.getState().edit(() => res.model, orderNow())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editable, say, t, rowNo])

  const hintsLeaving = (ids: string[]) => {
    const { model: m, layout: l } = usePrecedenceStore.getState()
    return leavingHints(m, l, ids)
  }

  const rowById = useMemo(() => new Map(rows.map(r => [r.id, r])), [rows])
  const qtyInfoOf = (id: string): QtyInfo | undefined => {
    const r = rowById.get(id)
    return r ? { freq: r.freq, simo: !!(r.simoGroup || '').trim() } : undefined
  }

  const pickedIds = () => rows.filter(r => picked.has(r.id)).map(r => r.id)

  const onMakeGroup = () => {
    const ids = pickedIds()
    const m = usePrecedenceStore.getState().model
    const res = makeGroup(m, ids)
    if (!res.ok) { say(res.reason === 'empty' ? t('levelSystem.prec.msg.pickFirst') : t('levelSystem.prec.msg.noKey')); return }
    const l = usePrecedenceStore.getState().layout
    const first = ids[0]
    const hint = (m.groupOf[first] ? l[m.groupOf[first]] : l[looseKey(first)])
    edit(() => res.model, hint ? { [res.key]: hint } : undefined)
    setPicked(new Set())
    setSelection({ type: 'group', key: res.key })
    say(t('levelSystem.prec.msg.madeGroup', { n: res.key.replace(/^\D+/, ''), count: ids.length }), true)
  }
  const onMakeAtomic = () => {
    const res = makeAtomic(usePrecedenceStore.getState().model, pickedIds())
    if (!res.ok) {
      say(res.reason === 'too_few' ? t('levelSystem.prec.msg.atomicTooFew')
        : res.reason === 'no_group' ? t('levelSystem.prec.msg.atomicNoGroup')
        : res.reason === 'cross_group' ? t('levelSystem.prec.msg.atomicCross') : t('levelSystem.prec.msg.noKey'))
      return
    }
    edit(() => res.model)
    setPicked(new Set())
    const issue = atomicQuantityIssues(res.model, qtyInfoOf).find(i => i.atomic === res.key)
    // 次數不一致不阻擋（系統只擋環與 atomic 跨 group），但要在建立當下白話提醒
    if (issue) say(qtyText(t, issue, rowNo), false)
    else say(t('levelSystem.prec.msg.madeAtomic', { n: res.key.replace(/^\D+/, '') }), true)
  }
  const onRemoveGroup = () => {
    const m = usePrecedenceStore.getState().model
    const ids = pickedIds().filter(id => m.groupOf[id])
    if (!ids.length) return
    edit(x => removeFromGroup(x, ids), hintsLeaving(ids))
    setPicked(new Set())
  }
  const onRemoveAtomic = () => {
    const m = usePrecedenceStore.getState().model
    const ids = pickedIds().filter(id => m.atomicOf[id])
    if (!ids.length) return
    edit(x => removeFromAtomic(x, ids))
    setPicked(new Set())
  }
  const onPanelEdit = (fn: (m: PModel) => PModel) => {
    const m = usePrecedenceStore.getState().model
    const after = fn(m)
    const left = Object.keys(m.groupOf).filter(id => !after.groupOf[id])
    edit(fn, hintsLeaving(left))
  }
  const undo = () => {
    if (!editable) return
    if (!usePrecedenceStore.getState().undoOnce(orderNow())) say(t('levelSystem.prec.undoNone'))
    setSelection(null)
  }
  const tidyUp = () => usePrecedenceStore.getState().doTidy(orderNow(), 600)

  // 鍵盤：Delete 刪選取的線；Ctrl＋Z 復原（輸入框裡不攔）
  useEffect(() => {
    const h = (ev: KeyboardEvent) => {
      const tg = ev.target as HTMLElement | null
      if (tg && (tg.tagName === 'INPUT' || tg.tagName === 'TEXTAREA' || tg.tagName === 'SELECT')) return
      if (!editable || view !== 'graph') return
      if ((ev.key === 'Delete' || ev.key === 'Backspace') && selection?.type === 'edge') {
        ev.preventDefault()
        edit(m => removeEdge(m, selection.pred, selection.row))
        setSelection(null)
      } else if ((ev.key === 'z' || ev.key === 'Z') && (ev.ctrlKey || ev.metaKey) && !ev.shiftKey) {
        ev.preventDefault()
        undo()
      }
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editable, view, selection, edit])

  // ── 儲存 ──
  async function saveWorksheetFirst(): Promise<boolean> {
    const { rows: rs } = useWiStore.getState()
    const lv = useLevelStore.getState()
    const payload = derive(rs, lv.levelMap, lv.groupMeta, rowNarr)
    const distanceSent = new Set(rs.filter(r => r.distanceStatusChanged).map(r => r.id))
    await save.saveBody(buildSaveBody(rs, payload, useWiStore.getState().revisionNo))
    useWiStore.getState().markClean(distanceSent)
    return true
  }

  async function doSave() {
    setSaveErr(null); setSaving(true)
    try {
      const wi = useWiStore.getState()
      const tableUnsaved = wi.dirty || (wi.levelBaseline !== null && wi.levelBaseline !== levelSnapshot())
      const bad = tableUnsaved ? badFrequencyRows(wi.rows) : []
      if (bad.length) { setSaveErr(t('workbench.frequencyRows', { list: bad.join(t('workbench.drafts.listSep')), max: MAX_FREQUENCY })); return }
      if (tableUnsaved) await saveWorksheetFirst()
      const ps = usePrecedenceStore.getState()
      // 舊的排（level）的工時表：就算沒改任何線，按儲存也是「改用新方式」（換算不出線時不自動轉，免得把排資料清成空的）
      const convert = ps.mode === 'level' && !ps.deriveIssue
      if (ps.loadedWs === activeWs && (ps.isDirty() || convert)) {
        const rev = useWiStore.getState().revisionNo ?? ps.loadedRevision
        if (rev == null) throw new Error('missing revision')
        const res = await putPrecedence(activeWs, toPutBody(ps.model, orderNow(), rev))
        useWiStore.getState().setRevisionMeta({ revisionNo: res.revision_no })
        ps.markSaved(res.revision_no)
        qc.setQueryData(['precedence', activeWs], res)  // 先換掉快取，免得重讀前用舊資料把剛存的蓋回去
      }
      usePrecedenceStore.getState().clearUndo()  // 存好了：舊快照會把剛存的狀態蓋回去
      setDismissed(new Set())
      for (const k of ['worksheet', 'precedence', 'lb-report', 'versions', 'wi-preview']) qc.invalidateQueries({ queryKey: [k, ...(k === 'wi-preview' || k === 'versions' ? [] : [activeWs])] })
      say(t('levelSystem.prec.saveOk'), true)
    } catch (e) {
      setSaveErr(t('levelSystem.prec.saveFailed', { message: resolveErrorMessage(e, i18n) }))
      // 後端指出有問題的動作（環、atomic 跨 group）：用紅框標出來
      if (e instanceof ApiError) {
        const d = e.detail as { detail?: { wi_row_ids?: unknown }; wi_row_ids?: unknown } | null
        const ids = d?.detail?.wi_row_ids ?? d?.wi_row_ids
        if (Array.isArray(ids)) {
          usePrecedenceStore.getState().setCycle(ids.filter((x): x is string => typeof x === 'string'))
          if (typeof ids[0] === 'string') { setSelection({ type: 'node', id: ids[0] }); setView('graph') }
        }
      }
    } finally { setSaving(false) }
  }

  // ── 檢查結果（已儲存內容）──
  const report = useLbReport(activeWs, revisionNo != null).data ?? null
  const stepOf = (id: string): string => labelOf(id)
  const notices = useMemo(
    () => buildNotices(report, [], { t, stepOf }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [report, t, rowNo],
  )
  const askCount = notices.filter(n => n.type === 'ask' && !(n.kind !== 'H_MACHINE_TIME' && dismissed.has(n.key))).length
  const errCount = notices.filter(n => n.type === 'err').length
  const ready = report !== null && !dirty

  const st = useMemo(() => stats(model, rows.map(r => r.id)), [model, rows])
  const violations = atomicViolations(model)
  const qtyIssues = useMemo(() => atomicQuantityIssues(model, qtyInfoOf), [model, rowById])  // eslint-disable-line react-hooks/exhaustive-deps
  const qtyBad = useMemo(() => new Set(qtyIssues.map(i => i.atomic)), [qtyIssues])
  const help = t('levelSystem.prec.help')

  const tabCls = (v: View) => `px-2 py-1 rounded text-xs border ${view === v ? 'bg-slate-700 text-white border-slate-700' : 'bg-white text-slate-600'}`

  return (
    <div className="space-y-2" data-testid="prec-page" data-loaded={loaded ? 'true' : 'false'}>
      <div className="flex flex-wrap items-center gap-2">
        {(['graph', 'line', 'export'] as View[]).map(v => (
          <button key={v} type="button" data-testid={v === 'line' ? 'subview-line' : `subview-${v}`} className={tabCls(v)} onClick={() => setView(v)}>
            {t(`levelSystem.prec.view.${v}`)}
          </button>
        ))}
        <div className="flex items-center gap-1 text-[11px]">
          {ready && askCount > 0 && <span data-testid="pill-ask" className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-800">{t('levelSystem.jobs.pill.ask', { count: askCount })}</span>}
          {ready && errCount > 0 && <span data-testid="pill-err" title={t('levelSystem.jobs.pill.errHint')} className="px-1.5 py-0.5 rounded bg-red-100 text-red-800 cursor-help">{t('levelSystem.jobs.pill.err', { count: errCount })}</span>}
          {ready && errCount > 0 && <span data-testid="pill-err-hint" className="text-[11px] text-slate-500 hidden xl:inline">{t('levelSystem.jobs.pill.errHint')}</span>}
          {ready && errCount === 0 && <span data-testid="pill-ok" className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800">{t('levelSystem.jobs.pill.ok')}</span>}
        </div>
        <div className="flex-1" />
        {dirty && <span data-testid="prec-dirty" className="text-xs px-1.5 py-0.5 rounded bg-amber-100 text-amber-800">{t('levelSystem.prec.unsaved')}</span>}
        {editable && view === 'graph' && (
          <>
            <button type="button" data-testid="prec-undo" title="Ctrl+Z" className="px-2 py-1 rounded text-xs border bg-white disabled:opacity-40" disabled={!undoCount} onClick={undo}>{t('levelSystem.prec.undo')}</button>
            <button type="button" data-testid="prec-tidy" title={t('levelSystem.prec.tidyHint')} className="px-2 py-1 rounded text-xs border bg-white" onClick={tidyUp}>{t('levelSystem.prec.tidy')}</button>
          </>
        )}
        {editable && (
          <button type="button" data-testid="jobs-save" disabled={saving || save.isPending}
            className="px-3 py-1 rounded text-xs border bg-sky-600 text-white border-sky-600 hover:bg-sky-700 disabled:opacity-50" onClick={doSave}>
            {saving ? t('levelSystem.prec.saving') : t('levelSystem.prec.save')}
          </button>
        )}
      </div>

      <p className="text-xs text-slate-600 bg-teal-50 border border-teal-200 rounded px-2 py-1" data-testid="prec-help-line">{help}</p>

      {!canEdit && <div data-testid="prec-readonly" className="text-xs bg-slate-100 border border-slate-200 rounded px-2 py-1 text-slate-700">{t('levelSystem.prec.readonly')}</div>}
      {prec.isLoading && <div className="text-xs text-slate-500">{t('levelSystem.prec.loading')}</div>}
      {prec.error && <div data-testid="prec-load-error" className="text-xs bg-red-50 border border-red-200 rounded px-2 py-1 text-red-800">{t('levelSystem.prec.loadFailed', { message: resolveErrorMessage(prec.error, i18n) })}</div>}
      {loaded && mode === 'level' && (
        <div data-testid="prec-level-note" className="text-xs bg-amber-50 border border-amber-200 rounded px-2 py-1 text-amber-900">
          {t('levelSystem.prec.levelNote')}
          {deriveIssue && <div data-testid="prec-derive-issue" className="mt-0.5" title={deriveIssue}>{t('levelSystem.prec.deriveIssue')}</div>}
        </div>
      )}
      {loaded && autoGroups > 0 && <div data-testid="prec-auto-groups" className="text-xs bg-sky-50 border border-sky-200 rounded px-2 py-1 text-sky-900">{t('levelSystem.prec.autoGroups', { count: autoGroups })}</div>}
      {loaded && dropped > 0 && <div data-testid="prec-dropped" className="text-xs bg-amber-50 border border-amber-200 rounded px-2 py-1 text-amber-900">{t('levelSystem.prec.droppedAtomics', { count: dropped })}</div>}
      {saveErr && (
        <div data-testid="prec-save-error" className="text-xs bg-red-50 border border-red-200 rounded px-2 py-1 text-red-800">
          {saveErr} {problemRows.length > 0 && t('levelSystem.prec.problemRows')}
        </div>
      )}
      {qtyIssues.length > 0 && (
        <div data-testid="prec-qty-warn" className="text-xs bg-amber-50 border border-amber-200 rounded px-2 py-1 text-amber-900 space-y-0.5">
          {qtyIssues.map(i => (
            <div key={i.atomic} data-testid={`prec-qty-warn-${i.atomic}`}>
              ⚠ {qtyText(t, i, rowNo)}{' '}
              <button type="button" className="underline text-sky-700" onClick={() => { setSelection({ type: 'node', id: i.bad[0].id }); setView('graph') }}>
                {t('levelSystem.jobs.notices.goto')}
              </button>
            </div>
          ))}
        </div>
      )}
      {violations.length > 0 && <div data-testid="prec-violation" className="text-xs text-red-700">{t('levelSystem.prec.msg.atomicCross')}</div>}

      {view === 'graph' && (
        <>
          <div className="relative grid grid-cols-1 lg:grid-cols-[300px_1fr_320px] gap-2 h-[calc(100vh-17rem)] min-h-[520px]">
            {toast && (
              <div data-testid="prec-toast" role="status"
                className={`absolute left-1/2 -translate-x-1/2 top-2 z-10 px-3 py-1.5 rounded text-xs text-white ${toast.ok ? 'bg-teal-700' : 'bg-red-700'}`}>
                {toast.text}
              </div>
            )}
            <PrecedenceLeft rows={rows} narr={rowNarr} model={model} picked={picked} setPicked={setPicked} editable={editable}
              onMakeGroup={onMakeGroup} onMakeAtomic={onMakeAtomic} onRemoveGroup={onRemoveGroup} onRemoveAtomic={onRemoveAtomic} />
            <PrecedenceCanvas rows={rows} narr={rowNarr} selection={selection} setSelection={setSelection} picked={picked} editable={editable} onConnect={connect} qtyBad={qtyBad} />
            <div className="border rounded-lg bg-white p-2 overflow-auto" data-testid="level-side-panel">
              <PrecedencePanel rows={rows} narr={rowNarr} model={model} selection={selection} setSelection={setSelection} editable={editable}
                report={report} onAddEdge={connect} onEdit={onPanelEdit} help={help} qtyIssues={qtyIssues} />
            </div>
          </div>
          <div className="text-xs text-slate-600 border rounded-lg bg-white px-3 py-2" data-testid="prec-stats">
            <b>{t('levelSystem.prec.stats', { edges: st.edges, groups: st.groups, atomics: st.atomics, isolated: st.isolated })}</b>
            <span className="ml-2 text-slate-500">{t('levelSystem.prec.statsNote')}</span>
          </div>
        </>
      )}

      {view === 'line' && (
        <div className="space-y-2">
          <WritebackPanel worksheetId={activeWs} editable={editable} />
          <p className="text-[11px] text-slate-400">{t('levelSystem.prec.reportNote')}</p>
          <LineView report={report} />
        </div>
      )}

      {view === 'export' && (
        <div className="space-y-2">
          <p className="text-[11px] text-slate-400">{t('levelSystem.prec.reportNote')}</p>
          <ExportPanel worksheetId={activeWs} saved={revisionNo != null && !dirty}
            onGoto={id => { setSelection({ type: 'node', id }); setView('graph') }} />
        </div>
      )}

      <Notices
        report={report}
        editable={editable}
        dismissed={dismissed}
        onDismiss={k => setDismissed(s => new Set(s).add(k))}
        onGoto={id => { setSelection({ type: 'node', id }); setView('graph') }}
      />
    </div>
  )
}
