// ADR-036 F2/F3：作業版產線視角「實際結果」區塊 ＋ 離線差異套用（走正門）。
// 顯示 LB 回寫的實際站別／人／件數與三種差異標記（cross_station／missing／offline_conflict），
// 並列出 offline 差異供 IE 勾選套用。文案一律使用者語言（「這一步被排到第 3 站，2 個人做」）。
// 純消費 useLbWriteback/useFetchWriteback/useApplyOffline；t() 產物不入 store。
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../shared/api/client'
import { useWiStore } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { useLbWriteback, useFetchWriteback, useApplyOffline, type WbMotion } from './api'
import { rereadWorksheet } from '../wi-workbench/useSaveWorkspace'

export function WritebackPanel({ worksheetId, editable }: { worksheetId: string; editable: boolean }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const rows = useWiStore(s => s.rows)
  const rowNarr = useRowNarr()
  const wb = useLbWriteback(worksheetId)
  const fetchWb = useFetchWriteback(worksheetId)
  const applyWb = useApplyOffline(worksheetId)

  const [form, setForm] = useState({ lb_project_id: '', lb_version_id: '', lb_result_id: '' })
  const [showForm, setShowForm] = useState(false)
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [applyMsg, setApplyMsg] = useState<string | null>(null)

  // wi_row_id → 「第 n 步『敘述』」的使用者語言標籤
  const stepLabel = useMemo(() => {
    const m: Record<string, string> = {}
    rows.forEach((r, i) => { m[r.id] = t('levelSystem.jobs.writeback.stepLabel', { n: i + 1, name: rowNarr(r) }) })
    return m
  }, [rows, rowNarr, t])
  const label = (id: string) => stepLabel[id] ?? id.slice(0, 8)

  // 座標常從網址／畫面複製，帶前後空白會被後端格式驗證擋成 422——送出前先去掉
  const trimmed = { lb_project_id: form.lb_project_id.trim(), lb_version_id: form.lb_version_id.trim(), lb_result_id: form.lb_result_id.trim() }

  async function doFetch() {
    setApplyMsg(null)
    try {
      await fetchWb.mutateAsync(trimmed)
      await qc.invalidateQueries({ queryKey: ['lb-writeback-latest', worksheetId] })
      setShowForm(false)
    } catch (e) {
      setApplyMsg(t('levelSystem.jobs.writeback.fetchFailed', { message: (e as ApiError).humanMessage || String(e) }))
    }
  }

  async function doApply() {
    if (checked.size === 0 || !wb.data) return
    // 回寫直接改 DB 但不加 revision：表上有未存檔修改時重讀會被保護擋下，之後存檔會把回寫蓋掉 → 先存檔
    if (useWiStore.getState().hasUnsaved()) { setApplyMsg(t('workbench.drafts.saveFirst')); return }
    setApplyMsg(null)
    try {
      const res = await applyWb.mutateAsync({ snapshot_id: wb.data.snapshot_id, wi_row_ids: [...checked] })
      const propagated = res.propagated.length
        ? t('levelSystem.jobs.writeback.propagated', { steps: res.propagated.map(label).join(t('levelSystem.listSeparator')) })
        : ''
      // 降級不寫進這則一次性訊息——它會被下一個動作蓋掉；改由下方常駐那行講（狀態存在 applied_rows）
      setApplyMsg(t('levelSystem.jobs.writeback.applied', { count: res.applied.length }) + (propagated ? ` ${propagated}` : ''))
      setChecked(new Set())
      void qc.invalidateQueries({ queryKey: ['lb-writeback-latest', worksheetId] })
      await rereadWorksheet(qc, worksheetId)
    } catch (e) {
      // 任一 E → 後端整批 rollback，一列都不套
      setApplyMsg(t('levelSystem.jobs.writeback.applyFailed', { message: (e as ApiError).humanMessage || String(e) }))
    }
  }

  // 取得表單（重新取得結果）
  const fetchForm = (
    <div className="flex flex-wrap items-center gap-1 text-[11px]" data-testid="writeback-fetch-form">
      {(['lb_project_id', 'lb_version_id', 'lb_result_id'] as const).map(k => (
        <input key={k} className="border rounded px-1 py-0.5 w-28" placeholder={t(`levelSystem.jobs.writeback.field.${k}`)}
          value={form[k]} onChange={e => setForm(f => ({ ...f, [k]: e.target.value }))} />
      ))}
      <button data-testid="writeback-fetch-go" className="px-2 py-0.5 rounded bg-sky-600 text-white disabled:opacity-50"
        disabled={fetchWb.isPending || !trimmed.lb_project_id || !trimmed.lb_version_id || !trimmed.lb_result_id}
        onClick={doFetch}>{t('levelSystem.jobs.writeback.refetch')}</button>
    </div>
  )

  // 無快照：引導取得（不報錯）
  if (wb.isError || (!wb.isLoading && !wb.data)) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-2 space-y-1" data-testid="writeback-panel">
        <div className="text-xs text-slate-500">{t('levelSystem.jobs.writeback.noSnapshot')}</div>
        {editable && (showForm ? fetchForm
          : <button data-testid="writeback-fetch-open" className="text-xs px-2 py-1 border rounded" onClick={() => setShowForm(true)}>
              {t('levelSystem.jobs.writeback.fetch')}
            </button>)}
        {applyMsg && <div className="text-[11px] text-red-700">{applyMsg}</div>}
      </div>
    )
  }
  if (wb.isLoading || !wb.data) return null

  const { summary, diff, fetched_at, applied_at } = wb.data
  // 非 'ok' 一律當成「那一關沒跑起來」（舊快照無此欄＝undefined，不誤報）
  const applyDegraded = wb.data.applied_report_status != null && wb.data.applied_report_status !== 'ok'
  const busy = summary.unattended_machine_policy === 'busy'
  const ew = diff.export_warnings
  const dropped = ew?.dropped_rows ?? []
  const droppedKnown = dropped.filter(r => r.reason !== 'unknown')
  const droppedUnknown = dropped.filter(r => r.reason === 'unknown')
  const taskList = (rs: Array<{ task_id: number }>) => rs.map(r => r.task_id).join(t('levelSystem.listSeparator'))

  // 依 diff.unmatched 的成員關係分組（不由 id 外觀推斷）：LB 有、這份工序表沒有的結果另成一區
  const unmatchedSet = new Set(diff.unmatched)
  const allEntries = Object.entries(diff.motions)
  const normalEntries = allEntries.filter(([wi]) => !unmatchedSet.has(wi))
  const externalEntries = allEntries.filter(([wi]) => unmatchedSet.has(wi))

  // 單一 motion 的站別／人／件數／標記；name 由呼叫端決定（正常步驟用步驟標籤，外來結果用中性序號）
  const renderMotion = (wi: string, mp: WbMotion, name: string, testId: string) => (
    <div key={wi} data-testid={testId} className="flex flex-wrap items-center gap-2 text-[11px] border-b border-slate-100 py-0.5">
      <span className="flex-1 min-w-0 truncate">{name}</span>
      <span className="text-slate-700">
        {mp.stations.length > 1
          ? t('levelSystem.jobs.writeback.stationsMulti', { workers: mp.workers.length })
          : t('levelSystem.jobs.writeback.station', { n: (mp.stations[0] ?? 0) + 1, workers: mp.workers.length })}
      </span>
      {mp.units_total != null && (
        // 只有 LB 標明 cyclic 的才算確定值；其餘（推算、日後新增的來源）一律標推算，出錯時落在保守的一邊
        <span className="text-slate-500" data-testid={`writeback-units-${wi}`}
          title={mp.units_source === 'cyclic' ? undefined : t('levelSystem.jobs.writeback.unitsInferredHint')}>
          {t(mp.units_source === 'cyclic' ? 'levelSystem.jobs.writeback.units' : 'levelSystem.jobs.writeback.unitsInferred', { n: mp.units_total })}
        </span>
      )}
      {/* LB 對這一步的件數沒有把握（§8 units_degraded）：不沉默、也不假裝正常。
          setup_not_one 的兩個數字本來就不該相等，不並排成「應為／實為」——只有 conservation 可比 */}
      {(mp.units_degraded ?? []).map((u, i) => (
        // 帶 LB 工作項編號：作業者要能回產線平衡找到是哪一列
        // basis-full：標記很長，擠在同一行會把步驟名稱壓到只剩一個字
        <span key={i} data-testid={`writeback-units-degraded-${wi}`} className="basis-full px-1 rounded bg-amber-100 text-amber-800">
          {u.reason === 'conservation'
            ? t('levelSystem.jobs.writeback.unitsDegraded.conservation', { sum: u.units_sum, quantity: u.quantity, task: u.task_id })
            : u.reason === 'setup_not_one'
              ? t('levelSystem.jobs.writeback.unitsDegraded.setup_not_one', { task: u.task_id })
              : t('levelSystem.jobs.writeback.unitsDegraded.unknown', { task: u.task_id })}
        </span>
      ))}
      {mp.cross_station && <span data-testid="mark-cross" className="px-1 rounded bg-red-100 text-red-800">{t('levelSystem.jobs.writeback.crossStation')}</span>}
      {mp.offline_conflict && <span className="px-1 rounded bg-amber-100 text-amber-800">{t('levelSystem.jobs.writeback.offlineConflict')}</span>}
    </div>
  )

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-2 space-y-2" data-testid="writeback-panel">
      {/* 來源座標 + 政策 + 重新取得 */}
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-600">
        <span className="font-semibold">{t('levelSystem.jobs.writeback.title')}</span>
        <span>{t('levelSystem.jobs.writeback.source', { project: summary.project_id, version: summary.version_id, result: summary.result_id })}</span>
        {fetched_at && <span>{t('levelSystem.jobs.writeback.fetchedAt', { at: new Date(fetched_at).toLocaleString() })}</span>}
        {busy && <span data-testid="writeback-policy-busy" className="px-1 rounded bg-amber-100 text-amber-800">{t('levelSystem.jobs.writeback.policyBusy')}</span>}
        {editable && (showForm ? fetchForm
          : <button data-testid="writeback-refetch" className="ml-auto px-2 py-0.5 border rounded" onClick={() => setShowForm(true)}>{t('levelSystem.jobs.writeback.refetch')}</button>)}
      </div>

      {/* LB 自述的丟列（§8 export_warnings）：對應鍵損壞、LB 沒輸出——不是「未排入」 */}
      {dropped.length > 0 && (
        // 筆數用**全部**丟列（後端只要有任何丟列就在缺口上加旗標，不分原因）。
        // 只有丟列清單本身被截到上限時，筆數才只是下限：那時講「至少」、不給「至多 N 步」
        <div data-testid="writeback-lb-dropped" className="text-[11px] text-amber-800 space-y-0.5">
          <div>
            {t(ew?.truncated && dropped.length >= ew.limit
              ? 'levelSystem.jobs.writeback.lbDroppedAtLeast' : 'levelSystem.jobs.writeback.lbDropped',
            { count: dropped.length, tasks: taskList(dropped) })}
          </div>
          {droppedKnown.length > 0 && (
            <div data-testid="writeback-lb-dropped-key-damaged">
              {t('levelSystem.jobs.writeback.lbDroppedKeyDamaged', { count: droppedKnown.length })}
            </div>
          )}
          {droppedUnknown.length > 0 && (
            // LB 有給原因、只是 MOST 不認得——不能替它編成「對應資料損壞」
            <div data-testid="writeback-lb-dropped-unknown">
              {t('levelSystem.jobs.writeback.lbDroppedUnknown', { count: droppedUnknown.length, tasks: taskList(droppedUnknown) })}
            </div>
          )}
        </div>
      )}
      {(ew?.unattached_units_degraded ?? 0) > 0 && (
        <div data-testid="writeback-lb-degraded-unattached" className="text-[11px] text-amber-800">
          {t('levelSystem.jobs.writeback.lbDegradedUnattached', { count: ew!.unattached_units_degraded })}
        </div>
      )}
      {ew?.truncated && (
        <div data-testid="writeback-lb-warnings-truncated" className="text-[11px] text-amber-800">
          {t('levelSystem.jobs.writeback.lbWarningsTruncated', { limit: ew.limit })}
        </div>
      )}

      {summary.units_baseline?.status === 'unavailable' && (
        <div data-testid="writeback-units-baseline-unavailable" className="text-[11px] text-amber-800">
          {t('levelSystem.jobs.writeback.unitsBaselineUnavailable')}
        </div>
      )}

      {/* 每個 motion 的實際站別／人／件數（使用者語言）＋差異標記 */}
      <div className="space-y-1" data-testid="writeback-placements">
        {normalEntries.map(([wi, mp]) => renderMotion(wi, mp, label(wi), `writeback-motion-${wi}`))}
        {diff.missing.map(m => (
          <div key={m.wi_row_id} data-testid="writeback-missing" className="text-[11px] text-slate-500 py-0.5">
            {label(m.wi_row_id)} — {t(`levelSystem.jobs.writeback.missing.${m.reason}`, t('levelSystem.jobs.writeback.missing.no_result'))}
            {m.lb_dropped_possible && (
              <span data-testid="writeback-missing-dropped-tag" className="ml-1 text-amber-700">
                {t('levelSystem.jobs.writeback.missingDroppedTag')}
              </span>
            )}
          </div>
        ))}
      </div>

      {externalEntries.length > 0 && (
        <div data-testid="writeback-external" className="space-y-1 rounded border border-slate-200 bg-slate-50 p-1">
          <div className="text-[11px] font-semibold text-slate-700">{t('levelSystem.jobs.writeback.externalTitle', { count: externalEntries.length })}</div>
          {externalEntries.map(([wi, mp], i) => renderMotion(wi, mp, t('levelSystem.jobs.writeback.externalItem', { n: i + 1 }), `writeback-external-motion-${wi}`))}
        </div>
      )}

      {/* 離線差異套用（走正門） */}
      {editable && diff.offline_diffs.length > 0 && (
        <div className="border-t border-slate-200 pt-1 space-y-1" data-testid="writeback-offline-diffs">
          <div className="text-[11px] font-semibold text-slate-700">{t('levelSystem.jobs.writeback.offlineTitle')}</div>
          {diff.offline_diffs.map(od => (
            <label key={od.wi_row_id} className="flex items-center gap-2 text-[11px]">
              <input type="checkbox" data-testid={`writeback-offline-${od.wi_row_id}`}
                checked={checked.has(od.wi_row_id)}
                onChange={e => setChecked(s => { const n = new Set(s); e.target.checked ? n.add(od.wi_row_id) : n.delete(od.wi_row_id); return n })} />
              <span className="flex-1 truncate">{label(od.wi_row_id)}</span>
              <span className="text-slate-500">{t('levelSystem.jobs.writeback.offlineVals', { most: String(od.most_offline), lb: String(od.lb_offline) })}</span>
            </label>
          ))}
          <button data-testid="writeback-apply-offline" className="text-xs px-2 py-1 rounded bg-sky-600 text-white disabled:opacity-50"
            disabled={applyWb.isPending || checked.size === 0}
            onClick={() => void useWiStore.getState().runWrite(worksheetId, doApply)}>{t('levelSystem.jobs.writeback.applyOffline')}</button>
        </div>
      )}
      {applied_at && <div className="text-[11px] text-emerald-700">{t('levelSystem.jobs.writeback.appliedAt', { at: new Date(applied_at).toLocaleString() })}</div>}
      {applyDegraded && (
        <div data-testid="writeback-apply-report-unavailable" className="text-[11px] text-amber-700">
          {t('levelSystem.jobs.writeback.applyReportUnavailable')}
        </div>
      )}
      {applyMsg && <div data-testid="writeback-apply-msg" className="text-[11px] text-slate-700">{applyMsg}</div>}
    </div>
  )
}
