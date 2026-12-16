// 工時表頁（ADR-041 §1，沿用 ADR-039 D5 的版面）：頂部固定狀態列＋六個步驟分頁。
//
// 步驟可自由切換（不是精靈）；每頁底部有「下一步」，分頁標題旁顯示該步是否完成。
// 步驟 1–4 由 WiWorkbench 畫（切到 5／6 時 WiWorkbench 仍掛著，表上的未存檔修改與編輯器內容不會消失；
// 重新掛載的 Level 也不會用伺服器資料蓋掉未存檔修改，見 useWorksheetWorkspace）。
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspace, type WorksheetStep } from '../../shared/workspace'
import { useWiStore } from '../wi-workbench/store'
import { useLevelStore } from '../level-system/store'
import { useWorksheet } from '../wi-workbench/api'
import { useDraftObjects, useDrafts } from '../wi-workbench/drafts/api'
import { useLayouts } from '../wi-workbench/distance/api'
import { useWorkRows } from '../wi-workbench/drafts/workRowsApi'
import { canEdit, useMe } from '../../shared/auth/useMe'
import { WiWorkbench } from '../wi-workbench/WiWorkbench'
import { LevelSystem } from '../level-system/LevelSystem'
import { StatusBadge } from './status'
import { Step4Panel } from './Step4Panel'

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
  // 用 SKU 的版本清單判斷步驟 1（讀工時表的設置會順便釘版；只看進度時不該釘）
  const { data: versions } = useLayouts(typeof objects?.sku_id === 'string' ? objects.sku_id : undefined)
  // 回應形狀不對（例：權限不足、測試的通用 mock）時當成沒有資料，不讓整頁壞掉
  const objList = Array.isArray(objects?.objects) ? objects!.objects : null
  const unzoned = (objList ?? []).filter((o) => !o.zone_id).length
  const workItems = Array.isArray(work?.items) ? work!.items : null
  const work4 = workItems
    ? workItems.filter((r) => r.kind === 'draft' || r.issues.some((i) => i.severity === 'block')).length
    : null
  const openDrafts = (drafts?.items ?? []).filter((d) => d.status === 'pending' || d.status === 'confirmed').length
  const checkRequired = !!wsData?.distance_check_required
  const unmarked = rows.filter((r) => !r.distanceStatus).length
  return {
    openDrafts,
    unzoned,
    unmarked: checkRequired ? unmarked : 0,
    // 完成標示只看已知條件；工序關係（Level）的完整性由核准檢查把關，這裡不標
    done: {
      1: Array.isArray(versions?.versions) && versions!.versions.length > 0,
      2: drafts != null && ((drafts.items ?? []).length > 0 || rows.length > 0),
      3: objList != null && objList.length > 0 && unzoned === 0,
      4: drafts != null && rows.length > 0 && openDrafts === 0 && (!checkRequired || unmarked === 0),
      5: false,
      6: wsData?.status === 'approved',
    } as Record<WorksheetStep, boolean>,
    // 步驟名後的數字＝這一步還有幾件事要人處理（ADR-041 §2.1）
    todo: { 1: 0, 2: 0, 3: unzoned, 4: work4 ?? openDrafts + (checkRequired ? unmarked : 0), 5: 0, 6: 0 } as Record<WorksheetStep, number>,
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
  useWiStore((s) => s.levelBaseline)
  useLevelStore((s) => s.levelMap)
  const unsaved = useWiStore.getState().hasUnsaved()
  // 離開工時表頁（使用者已確認放棄修改）→ 下次打開一定從伺服器重讀，不讓放棄的修改復活。
  // 切步驟不會卸載本頁，所以不影響「切步驟不遺失未存檔修改」。
  useEffect(() => () => { useWiStore.setState({ loadedWsId: null }) }, [])
  const p = useProgress(ws)

  const goList = () => {
    if (unsaved && !window.confirm(t('cases.page.unsavedConfirm'))) return
    window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'case' }))
  }
  const label = (s: WorksheetStep) => t(`cases.page.step${s}`)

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
            <span className="text-xs text-slate-500">
              {t('cases.contextBar.meta', { product: meta.productName, sku: meta.skuName, version: meta.versionNo })}
            </span>
            <StatusBadge status={meta.status} />
          </>
        ) : (
          <span className="text-xs text-slate-400">{t('cases.contextBar.editingContext')}</span>
        )}
        <span className="ml-auto flex flex-wrap items-center gap-2 text-xs" data-testid="ws-todo">
          {unsaved && <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800" data-testid="ws-unsaved">{t('cases.page.unsaved')}</span>}
          {p.openDrafts > 0 && (
            <button type="button" className="text-sky-700 underline" onClick={() => setStep(4)} data-testid="ws-todo-drafts">
              {t('cases.page.todoDrafts', { count: p.openDrafts })}
            </button>
          )}
          {p.unmarked > 0 && (
            <button type="button" className="text-red-600 underline" onClick={() => setStep(4)} data-testid="ws-todo-distance">
              {t('cases.page.todoDistance', { count: p.unmarked })}
            </button>
          )}
        </span>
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

      {/* 步驟 1–4：WiWorkbench 一直掛著 */}
      <WiWorkbench step={step} />
      {step === 5 && <LevelSystem />}
      {step === LAST && <Step4Panel worksheetId={ws} />}

      {step < LAST && (
        <div className="flex justify-end">
          <button type="button" data-testid="ws-next" onClick={() => setStep((step + 1) as WorksheetStep)}
            className="px-3 py-1.5 bg-sky-600 text-white rounded text-sm hover:bg-sky-700">
            {t('cases.page.next', { step: label((step + 1) as WorksheetStep) })}
          </button>
        </div>
      )}
    </div>
  )
}
