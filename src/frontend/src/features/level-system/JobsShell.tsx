// ADR-035 D10 F3/F4/F5/F6：作業版外殼。掛 LbPreview（dry-run debounce+latest-wins）取得 report；
// 子檢視切換（作業順序／產線視角）、頂部 pills、儲存／儲存並交出、開發者網格、通知面板（含去看/回答）。
// 顯示字串一律 t('levelSystem.*')；rowNarr/t 產物與 buildNotices 結果**不入 store**。
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe, canEdit } from '../../shared/auth/useMe'
import { ApiError } from '../../shared/api/client'
import { useWiStore } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { buildSaveBody } from '../wi-workbench/savePayload'
import { useSaveWorkspace } from '../wi-workbench/useSaveWorkspace'
import { useLevelStore } from './store'
import { useLbPreview, useValidateLevel, type LbReport, type LevelIssue } from './api'
import { derive } from './logic'
import { applyBaseline } from './jobsActions'
import { jobsFromStore } from './jobs'
import { buildNotices } from './notices'
import { JobsFlow } from './JobsFlow'
import { JobDrawer } from './JobDrawer'
import { LineView } from './LineView'
import { WritebackPanel } from './WritebackPanel'
import { Notices } from './Notices'
import { DevGrid } from './DevGrid'

type SubView = 'flow' | 'line'

interface PreviewError { n: number; message: string }

export function JobsShell({ activeWs }: { activeWs: string }) {
  const { t } = useTranslation()
  const { data: me } = useMe()
  const editable = canEdit(me)
  const rows = useWiStore(s => s.rows)
  const levelMap = useLevelStore(s => s.levelMap)
  const groupMeta = useLevelStore(s => s.groupMeta)
  const rowNarr = useRowNarr()

  const [dev, setDev] = useState(false)
  const preview = useLbPreview(activeWs, dev)
  const save = useSaveWorkspace(activeWs)
  const validate = useValidateLevel()

  const [report, setReport] = useState<LbReport | null>(null)
  const [levelIssues, setLevelIssues] = useState<LevelIssue[]>([])
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const [subView, setSubView] = useState<SubView>('flow')
  const [dismissed, setDismissed] = useState<Set<string>>(new Set())
  const [previewError, setPreviewError] = useState<PreviewError | null>(null)
  const [updating, setUpdating] = useState(false)
  const [baseline, setBaseline] = useState<{ jobCount: number } | null>(null)
  const [baselineWs, setBaselineWs] = useState<string>('')
  // 載入閘門（ADR-035 D10 收尾）：hydrate 與 baseline 都完成前不發預覽（否則 level 未還原 →
  // 後端回 E_LEVEL_INVALID + tasks_out=0，畫面閃「要處理 1」＋所有卡「約 0 秒」）。
  const [baselineDone, setBaselineDone] = useState<string>('')  // 已跑過 baseline 的 activeWs
  // hydrated = 每個現有列都有對應的 levelMap 項（hydrate 已把 rows 與 levelMap 灌成一致）。
  const hydrated = rows.length > 0 && rows.every(r => !!levelMap[r.id])
  const baselineApplied = baselineDone === activeWs
  const previewGateOpen = hydrated && baselineApplied

  // 節流：debounce + latest-wins。seq 遞增，onSuccess/onError 只認最新 seq。
  const seqRef = useRef(0)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // worksheet 切換 → 清 dismissed（session 級，附錄 A）+ 重置載入閘門
  useEffect(() => { setDismissed(new Set()); setReport(null); setPreviewError(null); setBaselineDone('') }, [activeWs])

  // baseline（附錄 A.4）：每個 worksheet 於 hydrate 完成後套用一次；跑完（不論是否有變動）開閘。
  useEffect(() => {
    if (baselineWs === activeWs) return
    if (!hydrated) return               // 等 hydrate 完成才判 baseline（否則讀到半灌的 store）
    setBaselineWs(activeWs)
    if (editable) {
      const res = applyBaseline()
      if (res.applied) setBaseline({ jobCount: res.jobCount })
    }
    setBaselineDone(activeWs)           // 開閘：預覽此後才會發
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeWs, hydrated, editable])

  function undoBaseline() {
    setBaseline(null)
    setBaselineWs('')
    useWiStore.getState().setRows([...useWiStore.getState().rows])
  }

  // rows/levelMap/groupMeta/dev 變動 → debounce 400ms 後 dry-run 預覽（latest-wins）。
  // 閘門：hydrate + baseline 未完成前不發（避免 level 未還原的 E_LEVEL_INVALID 閃錯）；閘門關閉時顯示 updating。
  useEffect(() => {
    if (!rows.length) { setReport(null); setUpdating(false); return }
    if (!previewGateOpen) { setUpdating(true); return }  // 閘門未開：pills 顯示 updating，不發請求
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => {
      const payload = derive(rows, levelMap, groupMeta, rowNarr)
      const baseRevision = useWiStore.getState().revisionNo
      const body = buildSaveBody(rows, payload, baseRevision)
      const mySeq = ++seqRef.current
      setUpdating(true)
      preview.mutate(body, {
        onSuccess: r => {
          if (mySeq !== seqRef.current) return  // stale
          setReport(r)
          setPreviewError(null)
          setUpdating(false)
        },
        onError: err => {
          if (mySeq !== seqRef.current) return  // stale
          setUpdating(false)
          // 422：後端指出某列 MOST 內容有問題 → 顯示錯誤條（n = 該列 index+1）。
          if (err instanceof ApiError && err.status === 422) {
            const detail = err.detail as Record<string, unknown> | null
            let n = 1
            const idx = detail && typeof detail === 'object' ? (detail.row_index ?? detail.index) : undefined
            if (typeof idx === 'number') n = idx + 1
            setPreviewError({ n, message: err.humanMessage })
          }
        },
      })
    }, 400)
    return () => { if (timerRef.current) clearTimeout(timerRef.current) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, levelMap, groupMeta, dev, previewGateOpen])

  // R1–R9 驗證（作業流程正常時應為空）；levelMap/rows 變動時重跑。
  useEffect(() => {
    if (!rows.length) { setLevelIssues([]); return }
    const payload = derive(rows, levelMap, groupMeta, rowNarr)
    let cancelled = false
    validate.mutate(payload, {
      onSuccess: res => { if (!cancelled) setLevelIssues(res.issues ?? []) },
      onError: () => { if (!cancelled) setLevelIssues([]) },
    })
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, levelMap, groupMeta])

  // pills：從 buildNotices 算 ask/err 數。stepOf 只為文字，這裡不需精準（用簡短標籤）。
  const stepOf = (wiRowId: string): string => {
    const i = rows.findIndex(r => r.id === wiRowId)
    return i < 0 ? '' : t('levelSystem.jobs.stepShort', { n: i + 1 })
  }
  const notices = useMemo(
    () => buildNotices(report, levelIssues, { t, stepOf }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [report, levelIssues],
  )
  const askCount = notices.filter(n => n.type === 'ask' && !(n.kind !== 'H_MACHINE_TIME' && dismissed.has(n.key))).length
  const errCount = notices.filter(n => n.type === 'err').length
  // 預覽是否已就緒（閘門開 + 有 report + 非更新中）；未就緒時只顯示 updating，不顯示 ask/err/ok。
  const ready = previewGateOpen && report !== null && !updating

  const onDismiss = (key: string) => setDismissed(s => new Set(s).add(key))

  // 去看：找到含此列的 job → 選取並切回作業順序（JobDrawer 依 selectedJobId 顯示步驟）。
  const onGoto = (wiRowId: string) => {
    const model = jobsFromStore(rows, levelMap, groupMeta)
    const job = model.jobs.find(j => [...j.steps, ...j.generalSteps].includes(wiRowId))
    if (job) {
      setSelectedJobId(job.id)
      setSubView('flow')
    }
  }

  async function doSave(): Promise<boolean> {
    const payload = derive(rows, levelMap, groupMeta, rowNarr)
    const baseRevision = useWiStore.getState().revisionNo
    // 這次送出的距離狀態列（存檔進行中又改的列保留旗標）
    const distanceSent = new Set(rows.filter((r) => r.distanceStatusChanged).map((r) => r.id))
    try {
      await save.saveBody(buildSaveBody(rows, payload, baseRevision))
      // 存檔成功＝表與 level 都已存。同 revision 的重讀會被「不蓋掉未存檔修改」的保護擋下（U3），所以要在這裡明確清除
      useWiStore.getState().markClean(distanceSent)
      return true
    } catch {
      return false
    }
  }

  async function doSaveAndExport() {
    const ok = await doSave()
    if (ok && errCount === 0) {
      window.location.href = `/api/v2/worksheets/${activeWs}/export/lb-csv`
    }
  }

  return (
    <div className="space-y-3">
      {/* 頂部工具列：子檢視切換 + pills + 動作按鈕 + dev */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1">
          <button
            data-testid="subview-flow"
            className={`px-2 py-1 rounded text-xs border ${subView === 'flow' ? 'bg-slate-700 text-white border-slate-700' : 'bg-white text-slate-600'}`}
            onClick={() => setSubView('flow')}>
            {t('levelSystem.jobs.view.flow')}
          </button>
          <button
            data-testid="subview-line"
            className={`px-2 py-1 rounded text-xs border ${subView === 'line' ? 'bg-slate-700 text-white border-slate-700' : 'bg-white text-slate-600'}`}
            onClick={() => setSubView('line')}>
            {t('levelSystem.jobs.view.line')}
          </button>
        </div>

        <div className="flex items-center gap-1 text-[11px]">
          {ready && askCount > 0 && (
            <span data-testid="pill-ask" className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-800">{t('levelSystem.jobs.pill.ask', { count: askCount })}</span>
          )}
          {ready && errCount > 0 && (
            <span data-testid="pill-err" className="px-1.5 py-0.5 rounded bg-red-100 text-red-800">{t('levelSystem.jobs.pill.err', { count: errCount })}</span>
          )}
          {ready && errCount === 0 && (
            <span data-testid="pill-ok" className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800">{t('levelSystem.jobs.pill.ok')}</span>
          )}
          {!ready && <span data-testid="preview-updating" className="text-slate-400">{t('levelSystem.jobs.preview.updating')}</span>}
          {ready && updating && <span data-testid="preview-updating" className="text-slate-400">{t('levelSystem.jobs.preview.updating')}</span>}
        </div>

        <div className="flex-1" />

        {editable && (
          <div className="flex items-center gap-2">
            <button
              data-testid="jobs-save"
              className="px-2 py-1 rounded text-xs border bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              disabled={save.isPending}
              onClick={doSave}>
              {t('levelSystem.jobs.save')}
            </button>
            <button
              data-testid="jobs-save-export"
              className="px-2 py-1 rounded text-xs border bg-sky-600 text-white border-sky-600 hover:bg-sky-700 disabled:opacity-50"
              disabled={save.isPending || !ready || errCount > 0}
              onClick={doSaveAndExport}>
              {t('levelSystem.jobs.saveAndExport')}
            </button>
            <label className="flex items-center gap-1 text-[11px] text-slate-500">
              <input data-testid="jobs-dev" type="checkbox" checked={dev} onChange={e => setDev(e.target.checked)} />
              {t('levelSystem.jobs.dev')}
            </label>
          </div>
        )}
      </div>

      {previewError && (
        <div data-testid="preview-error" className="text-xs bg-red-50 border border-red-200 text-red-800 rounded px-2 py-1">
          {t('levelSystem.jobs.preview.rowError', { n: previewError.n, message: previewError.message })}
        </div>
      )}

      {baseline && (
        <div className="flex items-center gap-2 text-xs bg-sky-50 border border-sky-200 rounded px-2 py-1" data-testid="baseline-notice">
          <span className="text-sky-800">{t('levelSystem.jobs.baseline.applied', { count: baseline.jobCount })}</span>
          <button className="text-sky-700 underline" onClick={undoBaseline}>{t('levelSystem.jobs.baseline.undo')}</button>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-[1fr_360px] gap-3">
        <div>
          <h3 className="font-semibold text-sm mb-1">{t('levelSystem.jobs.title')}</h3>
          <p className="text-xs text-slate-500 mb-2">{t('levelSystem.jobs.subtitle')}</p>
          {subView === 'flow' ? (
            <JobsFlow report={report} editable={editable} onSelect={setSelectedJobId} selectedJobId={selectedJobId} />
          ) : (
            <div className="space-y-2">
              <WritebackPanel worksheetId={activeWs} editable={editable} />
              <LineView report={report} />
            </div>
          )}
        </div>
        {/* 屬性面板固定在右側（ADR-041 §2.7）：捲動左邊的列表時不動，選第 400 列也直接看到它的屬性 */}
        <div className="rounded-xl border border-slate-200 bg-slate-50/40 p-2 lg:sticky lg:top-16 lg:self-start lg:max-h-[calc(100vh-5rem)] lg:overflow-y-auto"
          data-testid="level-side-panel">
          <JobDrawer jobId={selectedJobId} report={report} editable={editable} />
        </div>
      </div>

      <Notices
        report={report}
        levelIssues={levelIssues}
        editable={editable}
        dismissed={dismissed}
        onDismiss={onDismiss}
        onGoto={onGoto}
      />

      {dev && <DevGrid report={report} />}
    </div>
  )
}
