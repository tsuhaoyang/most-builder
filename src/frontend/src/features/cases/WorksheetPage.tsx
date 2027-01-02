// 工時表頁（ADR-041 §1，沿用 ADR-039 D5 的版面）：頂部固定狀態列＋六個步驟分頁。
//
// 步驟可自由切換（不是精靈）；每頁底部有「下一步」，分頁標題旁顯示該步是否完成。
// 步驟 1–4 由 WiWorkbench 畫（切到 5／6 時 WiWorkbench 仍掛著，表上的未存檔修改與編輯器內容不會消失；
// 重新掛載的 Level 也不會用伺服器資料蓋掉未存檔修改，見 useWorksheetWorkspace）。
import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useWorkspace, type WorksheetStep } from '../../shared/workspace'
import { pendingLeave, useLeaveAsk } from '../../shared/leaveGuard'
import { useWiStore } from '../wi-workbench/store'
import { isDistanceUnmarked } from '../wi-workbench/drafts/logic'
import { useLevelStore } from '../level-system/store'
import { usePrecedenceStore } from '../level-system/precedenceStore'
import { useWorksheet } from '../wi-workbench/api'
import { ApiError } from '../../shared/api/client'
import { useDraftObjects, useDrafts } from '../wi-workbench/drafts/api'
import { unzonedObjects, useWorksheetLayout, useWorksheetLayouts, useWorksheetObjects } from '../wi-workbench/distance/api'
import { useWorkRows } from '../wi-workbench/drafts/workRowsApi'
import { canEdit, useMe } from '../../shared/auth/useMe'
import { WiWorkbench } from '../wi-workbench/WiWorkbench'
import { LevelSystem } from '../level-system/LevelSystem'
import { StatusBadge } from './status'
import { SyncNotice } from './SyncNotice'
import { Step4Panel } from './Step4Panel'
import { SaveAsModal } from './SaveAsModal'

const STEPS: WorksheetStep[] = [1, 2, 3, 4, 5, 6]
const LAST: WorksheetStep = 6

function useProgress(ws: string) {
  const rows = useWiStore((s) => s.rows)
  const { data: wsData } = useWorksheet(ws)
  // 編輯區端點只開放 analyst 以上（viewer 讀不到草稿，也不需要這些待處理數）
  const { data: me } = useMe()
  const editor = canEdit(me)
  const { data: drafts } = useDrafts(ws, editor)
  // 步驟 4 的待處理數以後端的檢查為準（ADR-041 §3.4）：未確認的草稿＋已寫入但有擋下問題的列
  const { data: work } = useWorkRows(ws, editor)
  const { data: objects } = useDraftObjects(ws, editor)
  // 已寫入列用到的物件（viewer 也可讀）：沒有草稿時，步驟 3 的完成與否也要看它
  const { data: wsObjs } = useWorksheetObjects(ws)
  // 用這份工時表自己的設置版本清單判斷步驟 1（ADR-047：設置屬於工時表版本；讀取不會釘版）
  const { data: versions } = useWorksheetLayouts(ws)
  // 回應形狀不對（例：權限不足、測試的通用 mock）時當成沒有資料，不讓整頁壞掉
  const objList = Array.isArray(objects?.objects) ? objects!.objects : null
  // 要處理的物件：要歸區卻沒歸、歸到類別不符的區域（零件只當到哪裡等時用治具區，不必歸區；ADR-043 D1）
  const draftUnzoned = (objList ?? []).filter((o) => (o.needs_zone !== false && !o.zone_id) || o.zone_ok === false).length
  // 沒有草稿物件時改看已寫入列的物件：手不歸區；零件只有當目標物（去它放的地方拿）才要歸區
  const wsList = Array.isArray(wsObjs?.objects) ? wsObjs!.objects.filter((o) => o.kind !== 'hand') : null
  const useWs = (objList?.length ?? 0) === 0 && wsList != null && wsList.length > 0
  const wsUnzoned = unzonedObjects(wsList ?? []).length
  const unzoned = useWs ? wsUnzoned : draftUnzoned
  const objectTotal = useWs ? wsList!.length : (objList?.length ?? 0)
  const workItems = Array.isArray(work?.items) ? work!.items : null
  const work4 = workItems
    ? workItems.filter((r) => r.kind === 'draft' || r.issues.some((i) => i.severity === 'block')).length
    : null
  const openDrafts = (drafts?.items ?? []).filter((d) => d.status === 'pending' || d.status === 'confirmed').length
  // 「現在要做」用的細項（ADR-041 §3.4 的檢查，讀取時算）
  const blockedDrafts = (workItems ?? []).filter((r) => r.kind === 'draft' && r.issues.some((i) => i.severity === 'block')).length
  const rowDistance = (workItems ?? []).filter((r) => r.kind === 'row' && r.issues.some((i) => i.code === 'distance_missing')).length
  // 已寫入列其他擋下的問題（例：物件沒歸區），要回步驟 3
  const rowBlocked = (workItems ?? []).filter((r) => r.kind === 'row'
    && r.issues.some((i) => i.severity === 'block' && i.code !== 'distance_missing')).length
  const hasVersion = Array.isArray(versions?.versions) && versions!.versions.length > 0
  const checkRequired = !!wsData?.distance_check_required
  const unmarked = rows.filter(isDistanceUnmarked).length
  return {
    openDrafts,
    blockedDrafts,
    rowDistance,
    rowBlocked,
    editor,
    checked: workItems != null,
    objectsKnown: objList != null || wsList != null,
    objectCount: objectTotal,
    checkRequired,
    hasVersion,
    hasContent: drafts != null && ((drafts.items ?? []).length > 0 || rows.length > 0),
    approved: wsData?.status === 'approved',
    locked: wsData?.status === 'approved' || wsData?.status === 'retired',
    unzoned,
    unmarked: checkRequired ? unmarked : 0,
    // 完成標示只看已知條件；工序關係（Level）的完整性由核准檢查把關，這裡不標
    done: {
      1: hasVersion,
      2: drafts != null && ((drafts.items ?? []).length > 0 || rows.length > 0),
      3: objectTotal > 0 && unzoned === 0,
      4: drafts != null && rows.length > 0 && openDrafts === 0 && (!checkRequired || unmarked === 0),
      5: false,
      6: wsData?.status === 'approved',
    } as Record<WorksheetStep, boolean>,
    // 步驟名後的數字＝這一步還有幾件事要人處理（ADR-041 §2.1）
    todo: { 1: 0, 2: 0, 3: unzoned, 4: work4 ?? openDrafts + (checkRequired ? unmarked : 0), 5: 0, 6: 0 } as Record<WorksheetStep, number>,
  }
}

type Progress = ReturnType<typeof useProgress>

type GuideState = 'todo' | 'done' | 'info'

/** 這一步現在要做什麼（Howard 2026-12-17：要清楚知道下一個動作，以及哪些做完才往下）。回傳 i18n 鍵、參數與狀態：
 *  todo＝這一步還有事要做；done＝這一步的過關條件都滿足；info＝只給指示（步驟 5 不標完成、資料還在載入、唯讀身分）。
 *  不硬擋：條件沒滿足仍可切到下一步，只是清楚提示還差什麼。文字不得承諾系統沒有的行為（ADR-041 F6 追記）。 */
function nextAction(step: WorksheetStep, p: Progress, unsaved: boolean, levelOnly: boolean): { key: string; values?: Record<string, number>; state: GuideState } {
  if (!p.editor) return { key: 'cases.guide.readOnly', state: 'info' }
  if (p.locked && step < 6) return { key: 'cases.guide.locked', state: 'info' }  // 已核准／已退役：只能看，要改請另存新版
  switch (step) {
    case 1:
      return p.hasVersion ? { key: 'cases.guide.s1Done', state: 'done' } : { key: 'cases.guide.s1', state: 'todo' }
    case 2:
      return p.hasContent ? { key: 'cases.guide.s2Done', values: { count: p.openDrafts }, state: 'done' }
        : { key: 'cases.guide.s2', state: 'todo' }
    case 3:
      if (!p.objectsKnown) return { key: 'cases.guide.loading', state: 'info' }
      if (p.objectCount === 0) return { key: 'cases.guide.s3None', state: 'info' }
      if (p.unzoned > 0) return { key: 'cases.guide.s3', values: { count: p.unzoned }, state: 'todo' }
      return { key: 'cases.guide.s3Done', state: 'done' }
    case 4:
      if (unsaved) return { key: levelOnly ? 'cases.guide.s4UnsavedLevel' : 'cases.guide.s4Unsaved', state: 'todo' }
      if (!p.checked) return { key: 'cases.guide.loading', state: 'info' }
      if (p.blockedDrafts > 0) return { key: 'cases.guide.s4Blocked', values: { count: p.blockedDrafts }, state: 'todo' }
      if (p.rowBlocked > 0) return { key: 'cases.guide.s4RowBlocked', values: { count: p.rowBlocked }, state: 'todo' }
      if (p.openDrafts > 0) return { key: 'cases.guide.s4Confirm', values: { count: p.openDrafts }, state: 'todo' }
      if (p.rowDistance > 0) return { key: 'cases.guide.s4Distance', values: { count: p.rowDistance }, state: 'todo' }
      if (p.unmarked > 0) return { key: 'cases.guide.s4Unmarked', values: { count: p.unmarked }, state: 'todo' }
      if (!p.done[4]) return { key: 'cases.guide.s4Empty', state: 'todo' }
      return { key: p.checkRequired ? 'cases.guide.s4Done' : 'cases.guide.s4DoneNoDistance', state: 'done' }
    case 5:
      return { key: 'cases.guide.s5', state: 'info' }  // 步驟 5 不標完成（ADR-041 F4a）：完整性由核准檢查把關
    default:
      return p.approved ? { key: 'cases.guide.s6Done', state: 'done' } : { key: 'cases.guide.s6', state: 'todo' }
  }
}

export function WorksheetPage() {
  const { t } = useTranslation()
  const ws = useWorkspace((s) => s.activeWs)
  const meta = useWorkspace((s) => s.activeCaseMeta)
  const step = useWorkspace((s) => s.worksheetStep)
  const setStep = useWorkspace((s) => s.setWorksheetStep)
  // 訂閱表與 level 的變動，讓「未存檔」提示即時更新
  useWiStore((s) => s.dirty)
  const writing = useWiStore((s) => !!s.writing[ws])
  useWiStore((s) => s.levelBaseline)
  useLevelStore((s) => s.levelMap)
  usePrecedenceStore((s) => s.model)
  usePrecedenceStore((s) => s.baseline)
  const unsaved = useWiStore.getState().hasUnsaved()
  const levelOnly = unsaved && useWiStore.getState().levelOnlyUnsaved()
  // 離開工時表頁（使用者已確認放棄修改）→ 下次打開一定從伺服器重讀，不讓放棄的修改復活。
  // 切步驟不會卸載本頁，所以不影響「切步驟不遺失未存檔修改」。
  useEffect(() => () => { useWiStore.setState({ loadedWsId: null }); usePrecedenceStore.getState().reset() }, [])
  useLeaveAsk(useCallback(() => (useWiStore.getState().hasUnsaved() ? t('cases.page.unsavedConfirm') : null), [t]))
  // 重新整理／關閉分頁前提醒（網址路由後重新整理會停留原處，更該擋掉不小心丟修改）
  // listener 一直掛著，handler 內才讀 store（避免依賴 render 時的快照）
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => {
      if (!pendingLeave().length) return
      e.preventDefault()
      e.returnValue = ''
    }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [])
  const p = useProgress(ws)
  const guide = nextAction(step, p, unsaved, levelOnly)
  // ADR-047 5b：工時表不存在與無權都是 404（後端刻意不讓人分辨）；同一句話，不顯示步驟
  const wsQuery = useWorksheet(ws)
  const notFound = wsQuery.error instanceof ApiError && wsQuery.error.status === 404
  const qc = useQueryClient()
  const { data: me } = useMe()
  const layoutQ = useWorksheetLayout(ws)
  const [saveAsOpen, setSaveAsOpen] = useState(false)
  // 「編輯區還有 N 列」→ 步驟 4 並捲到確認區（WiWorkbench 一直掛著，commit 後區塊已在 DOM）
  const workbenchRef = useRef<HTMLDivElement>(null)
  const [scrollToConfirm, setScrollToConfirm] = useState(false)
  useEffect(() => {
    if (!scrollToConfirm || step !== 4) return
    workbenchRef.current?.querySelector('[data-testid="section-confirm"]')?.scrollIntoView({ block: 'start' })
    setScrollToConfirm(false)
  }, [scrollToConfirm, step])
  // 另存新版：已核准／已退役的工時表頂端一律看得到；唯讀身分停用並說明
  const showSaveAs = p.locked
  const canSaveAs = canEdit(me) && !!layoutQ.data?.sku_id

  const goList = () => window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'case' }))  // 要不要先問由 App 的 goTab 管
  const label = (s: WorksheetStep) => t(`cases.page.step${s}`)

  if (notFound) {
    return (
      <div className="space-y-3">
        <div className="bg-white rounded-xl border px-4 py-2 text-sm shadow-sm">
          <button type="button" onClick={goList}
            className="px-2 py-1 border rounded text-slate-600 hover:bg-slate-50 transition-colors">
            {t('cases.contextBar.back')}
          </button>
        </div>
        <div data-testid="ws-not-found" role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-6 text-sm text-amber-900">
          {t('cases.page.notFound')}
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {/* 狀態列（固定在頁面頂部） */}
      <div data-testid="case-context-bar"
        className="sticky top-0 z-30 bg-white rounded-xl border px-4 py-2 flex flex-wrap items-center gap-3 text-sm shadow-sm">
        <button type="button" onClick={goList}
          className="px-2 py-1 border rounded text-slate-600 hover:bg-slate-50 transition-colors">
          {t('cases.contextBar.back')}
        </button>
        {meta ? (
          <>
            <span className="font-medium text-slate-800">{meta.processName}</span>
            <span className="text-xs text-slate-500" data-testid="ws-version-label">
              {t('cases.contextBar.meta', { product: meta.productName, sku: meta.skuName, version: meta.versionNo, rev: wsQuery.data?.revision_no ?? 1 })}
            </span>
            <StatusBadge status={meta.status} />
          </>
        ) : (
          <span className="text-xs text-slate-400">{t('cases.contextBar.editingContext')}</span>
        )}
        {showSaveAs && (
          <button type="button" data-testid="ws-save-as" disabled={!canSaveAs} onClick={() => setSaveAsOpen(true)}
            title={canEdit(me) ? t('cases.saveAs.tip') : t('cases.page.viewerTip')}
            className="px-2.5 py-1 rounded bg-blue-600 text-white text-xs hover:bg-blue-700 disabled:opacity-40">
            {t('cases.saveAs.button')}
          </button>
        )}
        <span className="ml-auto flex flex-wrap items-center gap-2 text-xs" data-testid="ws-todo">
          {writing && <span className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-800" role="status" data-testid="ws-writing">{t('cases.page.writing')}</span>}
          {unsaved && !writing && <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800" data-testid="ws-unsaved">{t('cases.page.unsaved')}</span>}
          {p.openDrafts > 0 && (
            <button type="button" className="text-sky-700 underline" onClick={() => { setStep(4); setScrollToConfirm(true) }} data-testid="ws-todo-drafts">
              {t('cases.page.todoDrafts', { count: p.openDrafts })}
            </button>
          )}
          {p.unmarked > 0 && (
            <button type="button" className="text-red-600 underline" onClick={() => setStep(4)} data-testid="ws-todo-distance">
              {t('cases.page.todoDistance', { count: p.unmarked })}
            </button>
          )}
        </span>
        <SyncNotice ws={ws} />
      </div>

      {/* 步驟分頁 */}
      <div className="flex flex-wrap gap-1 border-b" role="tablist" aria-label={t('cases.page.stepsAria')}>
        {STEPS.map((s) => (
          <button key={s} type="button" role="tab" aria-selected={step === s} data-testid={`ws-step-${s}`}
            onClick={() => setStep(s)}
            className={`px-3 py-2 text-sm -mb-px border-b-2 ${step === s ? 'border-sky-600 text-sky-700 font-medium' : 'border-transparent text-slate-500 hover:text-slate-700'}`}>
            {s}. {label(s)}
            {p.todo[s] > 0 && <span className="ml-1 rounded-full bg-amber-100 px-1.5 text-xs text-amber-800" data-testid={`ws-step-${s}-todo`}>{p.todo[s]}</span>}
            {p.done[s] && <span className="ml-1 text-emerald-600" data-testid={`ws-step-${s}-done`} aria-label={t('cases.page.done')}>✓</span>}
          </button>
        ))}
      </div>

      {/* 現在要做什麼：這一步的下一個動作；做完了就指向下一步 */}
      {(() => {
        const a = guide
        const tone = a.state === 'done' ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
          : a.state === 'todo' ? 'border-sky-200 bg-sky-50 text-sky-900' : 'border-slate-200 bg-slate-50 text-slate-700'
        return (
          <div data-testid="ws-guide" data-state={a.state} role="status" aria-live="polite"
            className={`flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm ${tone}`}>
            <span className="font-medium">{t(`cases.guide.label.${a.state}`)}</span>
            <span>{t(a.key, a.values)}</span>
            {a.state !== 'todo' && p.editor && step < LAST && (
              <button type="button" className="ml-auto rounded bg-emerald-600 px-2.5 py-1 text-xs text-white" data-testid="ws-guide-next"
                onClick={() => setStep((step + 1) as WorksheetStep)}>
                {t('cases.page.next', { step: label((step + 1) as WorksheetStep) })}
              </button>
            )}
          </div>
        )
      })()}

      {saveAsOpen && ws && layoutQ.data?.sku_id && (
        <SaveAsModal worksheetId={ws} skuId={layoutQ.data.sku_id} versionNo={meta?.versionNo ?? ''}
          hasLayout={!!layoutQ.data.layout} onClose={() => setSaveAsOpen(false)}
          onCloned={(r) => {
            setSaveAsOpen(false)
            void qc.invalidateQueries({ queryKey: ['cases'] })
            const m = useWorkspace.getState().activeCaseMeta
            // 明確行為：切到新版後一律回步驟 1（不沿用舊版停留的步驟）
            useWorkspace.getState().setWorksheetStep(1)
            useWorkspace.getState().setActiveCase(r.new_worksheet_id, {
              processName: m?.processName ?? '', productName: m?.productName ?? '', skuName: m?.skuName ?? '',
              versionNo: r.version_no, status: r.status,
            })
          }} />
      )}

      {/* 步驟 1–4：WiWorkbench 一直掛著 */}
      {/* 寫入工時表並重讀的期間整塊鎖住：這時改的內容會被讀回的資料蓋掉。inert 擋拖曳與點選，disabled 擋欄位與按鈕。步驟分頁不鎖 */}
      <fieldset disabled={writing} inert={writing} aria-busy={writing} className="min-w-0 space-y-3" data-testid="ws-body">
        <div ref={workbenchRef}><WiWorkbench step={step} /></div>
        {step === 5 && <LevelSystem />}
        {step === LAST && <Step4Panel worksheetId={ws} />}
      </fieldset>

      {step < LAST && (
        <div className="flex items-center justify-end gap-3">
          {guide.state === 'todo' && (
            <span className="text-xs text-amber-700" data-testid="ws-next-hint">{t('cases.guide.notReady')}</span>
          )}
          <button type="button" data-testid="ws-next" onClick={() => setStep((step + 1) as WorksheetStep)}
            className="px-3 py-1.5 bg-sky-600 text-white rounded text-sm hover:bg-sky-700">
            {t('cases.page.next', { step: label((step + 1) as WorksheetStep) })}
          </button>
        </div>
      )}
    </div>
  )
}
