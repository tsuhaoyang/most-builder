// 工時表頁步驟 6：審核發布（ADR-041 §2.8；沿用 ADR-039 D5 的核准與匯出）。
//
// 檢查清單只是提示（以畫面上的列為準，含未存檔）；能不能核准一律由後端決定。
// 核准被擋時依錯誤碼指回對應步驟：WORKSHEET_EMPTY → 步驟 2；DISTANCE_STATUS_MISSING、DISTANCE_OUTDATED（區域搬動後沒重算）→ 步驟 4（列出列號）；工序關係相關 → 步驟 5。
// 畫面上已知會擋下的條件（沒有動作、有列沒標距離、有未存檔修改）會先停用「核准」並列出原因；
// 編輯區還有沒寫入的列後端不擋（ADR-038 I2：草稿不進核准流程），顯示提示橫幅、不停用「核准」，按下時再問一次；
// 工序關係有「要處理」按下時也再問一次；沒有工作站設置、物件沒歸區只提醒（2027-01-02 裁決第 1 題）；
// 不一定完整（例如工序關係的問題要核准時才知道），詳細原因以後端為準。
// 核准只在該線別最新版上（守則 §1；後端同樣擋，BL-ENG-25）；退役不限。
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '../../shared/api/client'
import { useMe, canPublish, canEdit, isAdmin } from '../../shared/auth/useMe'
import { useWorkspace, type WorksheetStep } from '../../shared/workspace'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { useWiStore } from '../wi-workbench/store'
import { isDistanceUnmarked } from '../wi-workbench/drafts/logic'
import { useLevelStore } from '../level-system/store'
import { usePrecedenceStore } from '../level-system/precedenceStore'
import { useWorksheet } from '../wi-workbench/api'
import { useDrafts } from '../wi-workbench/drafts/api'
import { useWorkRows } from '../wi-workbench/drafts/workRowsApi'
import { pendingDrawer, usePendingDrawerRow } from '../../shared/leaveGuard'
import { unzonedObjects, useWorksheetLayout, useWorksheetObjects } from '../wi-workbench/distance/api'
import { useLbReport } from '../level-system/api'
import { buildNotices, type TFn } from '../level-system/notices'
import { useApproveWorksheet, useRetireWorksheet, useWorksheetVersions, isLatestOfLine } from './api'
import { ExportActions } from './ExportActions'
import { AuditTimeline } from './AuditTimeline'
import { CandidateVocabPanel } from './CandidateVocabPanel'

const LEVEL_CODES = new Set(['LEVEL_VALIDATION_FAILED', 'LEVEL_VALIDATION_REQUIRED', 'LEVEL_POLICY_MISMATCH'])

/** 核准錯誤要指回哪一步、列出哪些列號（後端只列前幾列，總數看 missing_count）。 */
function approveBlock(e: unknown): { step: WorksheetStep; rows?: { key: 'distanceMissingRows' | 'distanceOutdatedRows'; list: string; count: number }; ids?: string[] } | null {
  if (!(e instanceof ApiError)) return null
  if (LEVEL_CODES.has(e.code ?? '')) return { step: 5 }
  if (e.code === 'WORKSHEET_EMPTY') return { step: 2 }
  if (e.code !== 'DISTANCE_STATUS_MISSING' && e.code !== 'DISTANCE_OUTDATED') return null
  const d = (e.detail as { detail?: { rows?: Array<{ seq_no: number; wi_row_id?: string }>; missing_count?: number; outdated_count?: number } } | null)?.detail
  const key = e.code === 'DISTANCE_OUTDATED' ? 'distanceOutdatedRows' as const : 'distanceMissingRows' as const
  const total = d?.missing_count ?? d?.outdated_count
  const ids = (d?.rows ?? []).map((r) => r.wi_row_id).filter((x): x is string => typeof x === 'string')
  const seqs = (d?.rows ?? []).map((r) => r.seq_no).filter((n) => Number.isInteger(n))
  if (!seqs.length) return { step: 4, ids }
  return {
    step: 4, ids,
    rows: { key, list: seqs.map((n) => `#${n}`).join(', '), count: Number.isInteger(total) ? total! : seqs.length },
  }
}

export function Step4Panel({ worksheetId }: { worksheetId: string }) {
  const { t, i18n } = useTranslation()
  const { data: me } = useMe()
  const setStep = useWorkspace((s) => s.setWorksheetStep)
  const versions = useWorksheetVersions(worksheetId)
  const { data: wsData } = useWorksheet(worksheetId)
  const draftsQ = useDrafts(worksheetId)
  const drafts = draftsQ.data
  const rows = useWiStore((s) => s.rows)
  // 表、level 任一變動都要重算「未存檔」（hasUnsaved 也比對 level 快照）
  useWiStore((s) => s.dirty)
  useWiStore((s) => s.levelBaseline)
  useLevelStore((s) => s.levelMap)
  usePrecedenceStore((s) => s.model)
  usePrecedenceStore((s) => s.baseline)
  const unsaved = useWiStore.getState().hasUnsaved()
  // BL-ENG-28：只有工序關係沒存（例：步驟 3 第一次打開時自動整理）→ 指回步驟 3，不是步驟 2
  const levelOnly = unsaved && useWiStore.getState().levelOnlyUnsaved()
  const approve = useApproveWorksheet(worksheetId)
  const retire = useRetireWorksheet(worksheetId)

  const status = versions.data?.status ?? wsData?.status ?? ''
  const latest = isLatestOfLine(versions.data)
  const checkRequired = !!wsData?.distance_check_required
  const unmarked = checkRequired ? rows.filter(isDistanceUnmarked).length : 0
  const openDrafts = (drafts?.items ?? []).filter((d) => d.status === 'pending' || d.status === 'confirmed').length
  // 裁決 1(d)：只提醒，不擋也不再問。沒有工作站設置就歸不了區，只說前者
  const asking = status === 'draft' && canPublish(me) && latest
  const { data: layout } = useWorksheetLayout(worksheetId)
  const { data: objects } = useWorksheetObjects(worksheetId)
  const noStation = !!layout && !layout.layout
  const unzoned = noStation || !Array.isArray(objects?.objects) ? 0 : unzonedObjects(objects!.objects).length
  const report = useLbReport(worksheetId, false)  // 按下「核准」時才查
  const [checking, setChecking] = useState(false)
  const [drawerRow, setDrawerRow] = useState<string | null>(null)
  const pendingRow = usePendingDrawerRow()
  if (drawerRow && pendingRow !== drawerRow) setDrawerRow(null)  // 套用或關掉抽屜後，提示就不再成立
  const { data: workRows } = useWorkRows(worksheetId, asking)
  /** 按「核准」：工序關係有「要處理」、還有草稿沒寫入 → 再問一次（裁決 1(b)(c)）。按下的當下重讀，不用畫面上的舊資料。 */
  async function onApprove() {
    // 抽屜有沒套用的修改：核准的會是舊內容，先擋（比照「確認全部」）
    const open = pendingDrawer()
    setDrawerRow(open ? open.rowId : null)
    if (open) return
    setChecking(true)
    try {
      const [rep, dr] = await Promise.all([report.refetch(), draftsQ.refetch()])
      const errs = rep.data && !rep.isError
        ? buildNotices(rep.data, [], { t: t as unknown as TFn, stepOf: () => '' }).filter((n) => n.type === 'err').length : null
      const waiting = dr.data && !dr.isError ? dr.data.items.filter((d) => d.status === 'pending' || d.status === 'confirmed').length : null
      const ask = [
        errs === null ? t('cases.step4.ask.levelUnknown') : errs > 0 ? t('cases.step4.ask.level', { count: errs }) : null,
        waiting === null ? t('cases.step4.ask.draftsUnknown') : waiting > 0 ? t('cases.step4.ask.drafts', { count: waiting }) : null,
      ].filter(Boolean)
      if (ask.length && !window.confirm([...ask, t('cases.step4.ask.go')].join('\n'))) return
    } finally { setChecking(false) }
    approve.mutate(undefined, { onSuccess: () => syncMeta('approved') })
  }
  const block = approve.isError ? approveBlock(approve.error) : null

  const canApprove = asking
  // 已知會擋下核准的條件（資料還在載入時不判斷，免得閃一下錯誤提示）
  const loaded = !!wsData && !!drafts
  const blockers: Array<{ key: string; text: string; step: WorksheetStep; ids?: string[] }> = []
  if (loaded && (wsData?.rows.length ?? 0) === 0) blockers.push({ key: 'empty', text: t('cases.step4.block.empty'), step: 2 })
  if (loaded && unmarked > 0) blockers.push({ key: 'distance', text: t('cases.step4.block.distance', { count: unmarked }), step: 4,
    ids: rows.filter(isDistanceUnmarked).map((r) => r.id) })
  // 退役不限最新版：核准新版不會自動退役舊的已核准版（BL-ENG-25）
  const canRetire = status === 'approved' && isAdmin(me)

  // 核准／退役後同步狀態列的狀態
  const syncMeta = (next: string) => {
    const meta = useWorkspace.getState().activeCaseMeta
    if (meta) useWorkspace.getState().setActiveCase(worksheetId, { ...meta, status: next })
  }

  // 同一個原因只講一次：下方（還不能核准清單、編輯區橫幅）已經有說明時，檢查清單那一列只留狀態記號與「見下方」
  const shownBelow = new Set<string>()
  if (canApprove && loaded) {
    if (blockers.some((b) => b.key === 'empty')) shownBelow.add('rows')
    if (blockers.some((b) => b.key === 'distance')) shownBelow.add('distance')
    if (openDrafts > 0) shownBelow.add('drafts')
  }

  // ok：true 已就緒、false 要處理、null 由核准時後端檢查（畫面無法事先判斷）
  type Item = { key: string; ok: boolean | null; text: string; step?: WorksheetStep }
  const items: Item[] = [
    { key: 'rows', ok: rows.length > 0, text: rows.length > 0 ? t('cases.step4.rowsOk', { count: rows.length }) : t('cases.step4.rowsNone'), step: 2 },
    { key: 'unsaved', ok: !unsaved, text: !unsaved ? t('cases.step4.saved') : levelOnly ? t('cases.step4.unsavedLevel') : t('cases.step4.unsaved'), step: levelOnly ? 5 : 4 },
    { key: 'drafts', ok: openDrafts === 0, text: openDrafts ? t('cases.step4.drafts', { count: openDrafts }) : t('cases.step4.draftsNone'), step: 4 },
    {
      key: 'distance', ok: unmarked === 0, step: 4,
      text: !checkRequired ? t('cases.step4.distanceNotRequired') : unmarked ? t('cases.step4.distance', { count: unmarked }) : t('cases.step4.distanceOk'),
    },
    { key: 'level', ok: null, text: t('cases.step4.level'), step: 5 },
  ]

  return (
    <div className="space-y-4" data-testid="ws-step-4-panel">
      <section className="bg-white rounded-xl border p-4 space-y-2">
        <h2 className="font-semibold">{t('cases.step4.checkTitle')}</h2>
        <p className="text-xs text-slate-500">{t('cases.step4.checkHint')}</p>
        <ul className="space-y-1 text-sm" data-testid="ws-checklist">
          {items.map((it) => (
            <li key={it.key} className="flex items-center gap-2" data-testid={`check-${it.key}`} data-ok={it.ok}>
              <span className={it.ok ? 'text-emerald-600' : it.ok === false ? 'text-amber-600' : 'text-slate-400'} aria-hidden>
                {it.ok ? '✓' : it.ok === false ? '!' : '·'}
              </span>
              <span className="flex-1">{shownBelow.has(it.key) ? t('cases.step4.seeBelow') : it.text}</span>
              {it.step && it.ok !== true && !shownBelow.has(it.key) && (
                <button type="button" className="text-xs text-sky-700 underline" onClick={() => setStep(it.step!)}>
                  {t('cases.step4.goStep', { step: it.step })}
                </button>
              )}
            </li>
          ))}
        </ul>
      </section>

      <section className="bg-white rounded-xl border p-4 space-y-2">
        <h2 className="font-semibold">{t('cases.step4.approveTitle')}</h2>
        {!latest && versions.data && <p className="text-sm text-amber-700" data-testid="step4-not-latest">{t('cases.step4.notLatest')}</p>}
        {/* 核准的是伺服器上的版本：表上還有未存檔修改時先存檔 */}
        {canApprove && unsaved && <p className="text-sm text-amber-700" data-testid="step4-save-first">{levelOnly ? t('cases.step4.saveFirstLevel') : t('cases.step4.saveFirst')}</p>}
        {status === 'draft' && !canPublish(me) && <p className="text-xs text-slate-500">{t('cases.step4.needApprover')}</p>}
        {canApprove && loaded && openDrafts > 0 && (
          <div className="rounded border border-sky-200 bg-sky-50 p-2 text-sm text-sky-900 flex items-center gap-2" data-testid="approve-drafts-note">
            <span className="flex-1">{t('cases.step4.block.drafts', { count: openDrafts })}</span>
            <button type="button" className="text-xs text-sky-700 underline" data-testid="approve-drafts-go"
              onClick={() => setStep(4)}>{t('cases.step4.goStep', { step: 4 })}</button>
          </div>
        )}
        {canApprove && (noStation || unzoned > 0) && (
          <div className="rounded border border-sky-200 bg-sky-50 p-2 text-sm text-sky-900 flex items-center gap-2" data-testid="approve-station-note">
            <span className="flex-1">{noStation ? t('cases.step4.noStation') : t('cases.step4.unzoned', { count: unzoned })}</span>
            <button type="button" className="text-xs text-sky-700 underline" onClick={() => setStep(noStation ? 1 : 3)}>
              {t('cases.step4.goStep', { step: noStation ? 1 : 3 })}</button>
          </div>
        )}
        {canApprove && blockers.length > 0 && (
          <div className="rounded border border-amber-200 bg-amber-50 p-2 text-sm text-amber-900" data-testid="approve-blockers">
            <p className="font-medium">{t('cases.step4.block.title')}</p>
            <ul className="mt-1 space-y-0.5">
              {blockers.map((b) => (
                <li key={b.key} className="flex items-center gap-2" data-testid={`approve-blocker-${b.key}`}>
                  <span className="flex-1">・{b.text}</span>
                  <button type="button" className="text-xs text-sky-700 underline" onClick={() => { useWorkspace.getState().setFocusRowIds(b.ids ?? []); setStep(b.step) }}
                    data-testid={`approve-blocker-go-${b.key}`}>
                    {t('cases.step4.goStep', { step: b.step })}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          {canApprove && (
            <button type="button" disabled={approve.isPending || checking || unsaved || blockers.length > 0} data-testid="step4-approve"
              onClick={() => void onApprove()}
              className="px-3 py-1.5 bg-emerald-600 text-white rounded text-sm disabled:opacity-40 hover:bg-emerald-700">
              {approve.isPending ? t('cases.detail.processing') : t('cases.detail.approve')}
            </button>
          )}
          {canRetire && (
            <button type="button" disabled={retire.isPending} data-testid="step4-retire"
              onClick={() => { if (window.confirm(t('cases.step4.retireConfirm'))) retire.mutate(undefined, { onSuccess: () => syncMeta('retired') }) }}
              className="px-3 py-1.5 bg-slate-600 text-white rounded text-sm disabled:opacity-40 hover:bg-slate-700">
              {retire.isPending ? t('cases.detail.processing') : t('cases.detail.retire')}
            </button>
          )}
          {status === 'approved' && <span className="text-sm text-emerald-700" data-testid="step4-approved">{t('cases.step4.approved')}</span>}
        </div>
        {drawerRow && (
          <p role="alert" className="text-sm text-amber-700" data-testid="approve-drawer-pending">
            {t('cases.step4.drawerPending', { pos: workRows?.items.find((r) => r.id === drawerRow)?.position ?? '?' })}</p>
        )}
        {approve.isError && (
          <div className="text-sm text-red-600" data-testid="approve-error" role="alert">
            {t('cases.detail.approveFailed', { message: resolveErrorMessage(approve.error, i18n) })}
            {block?.rows && <span className="block">{t(`cases.detail.${block.rows.key}`, { list: block.rows.list, count: block.rows.count })}</span>}
            {block && (
              <button type="button" className="block text-sky-700 underline" data-testid="approve-error-go" onClick={() => { useWorkspace.getState().setFocusRowIds(block.ids ?? []); setStep(block.step) }}>
                {t('cases.step4.goStep', { step: block.step })}
              </button>
            )}
          </div>
        )}
        {retire.isError && (
          <p className="text-sm text-red-600">{t('cases.detail.retireFailed', { message: resolveErrorMessage(retire.error, i18n) })}</p>
        )}
      </section>

      {canEdit(me) && (
        <section className="bg-white rounded-xl border p-4">
          <CandidateVocabPanel worksheetId={worksheetId} editable={status === 'draft'} />
        </section>
      )}

      <section className="bg-white rounded-xl border p-4">
        <ExportActions key={worksheetId} worksheetId={worksheetId} />
      </section>

      <section className="bg-white rounded-xl border p-4">
        <AuditTimeline processVersionId={versions.data?.process_version_id ?? null} userCanPublish={canPublish(me)} />
      </section>
    </div>
  )
}
