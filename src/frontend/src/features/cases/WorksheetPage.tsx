// 工時表頁（ADR-039 D5）：頂部固定狀態列＋四個步驟分頁。
//
// 步驟可自由切換（不是精靈）；每頁底部有「下一步」，分頁標題旁顯示該步是否完成。
// 步驟 1、2 由 WiWorkbench 畫（切到 3／4 時 WiWorkbench 仍掛著，表上的未存檔修改與編輯器內容不會消失；
// 重新掛載的 Level 也不會用伺服器資料蓋掉未存檔修改，見 useWorksheetWorkspace）。
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspace, type WorksheetStep } from '../../shared/workspace'
import { useWiStore } from '../wi-workbench/store'
import { useLevelStore } from '../level-system/store'
import { useWorksheet } from '../wi-workbench/api'
import { useDrafts } from '../wi-workbench/drafts/api'
import { WiWorkbench } from '../wi-workbench/WiWorkbench'
import { LevelSystem } from '../level-system/LevelSystem'
import { StatusBadge } from './status'

const STEPS: WorksheetStep[] = [1, 2, 3, 4]

function useProgress(ws: string) {
  const rows = useWiStore((s) => s.rows)
  const { data: wsData } = useWorksheet(ws)
  const { data: drafts } = useDrafts(ws)
  const openDrafts = (drafts?.items ?? []).filter((d) => d.status === 'pending' || d.status === 'confirmed').length
  const checkRequired = !!wsData?.distance_check_required
  const unmarked = rows.filter((r) => !r.distanceStatus).length
  return {
    openDrafts,
    unmarked: checkRequired ? unmarked : 0,
    // 完成標示只看已知條件；工序關係（Level）的完整性由核准檢查把關，這裡不標
    done: {
      1: drafts != null && rows.length > 0 && openDrafts === 0,
      2: rows.length > 0 && (!checkRequired || unmarked === 0),
      3: false,
      4: wsData?.status === 'approved',
    } as Record<WorksheetStep, boolean>,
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
            <button type="button" className="text-sky-700 underline" onClick={() => setStep(1)} data-testid="ws-todo-drafts">
              {t('cases.page.todoDrafts', { count: p.openDrafts })}
            </button>
          )}
          {p.unmarked > 0 && (
            <button type="button" className="text-red-600 underline" onClick={() => setStep(2)} data-testid="ws-todo-distance">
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
            {p.done[s] && <span className="ml-1 text-emerald-600" data-testid={`ws-step-${s}-done`} aria-label={t('cases.page.done')}>✓</span>}
          </button>
        ))}
      </div>

      {/* 步驟 1、2：WiWorkbench 一直掛著 */}
      <WiWorkbench step={step} />
      {step === 3 && <LevelSystem />}
      {step === 4 && (
        <div className="bg-white rounded-xl border p-6 text-sm text-slate-600 space-y-2" data-testid="ws-step-4-panel">
          <p>{t('cases.page.step4Hint')}</p>
          <button type="button" onClick={goList} className="px-3 py-1.5 border rounded hover:bg-slate-50">
            {t('cases.page.step4Go')}
          </button>
        </div>
      )}

      {step < 4 && (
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
