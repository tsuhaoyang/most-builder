import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTextTranslations } from './textTranslations'
import { useRuleSetOptions, useVocab, useSaveWorksheet, type DefaultRuleSetInfo } from './api'
import { useWiStore, type Row } from './store'
import { useMe, canEdit, isAdmin } from '../../shared/auth/useMe'
import { failuresOf, useWorkspace, type WorksheetStep } from '../../shared/workspace'
import { TMU_SEC } from '../../shared/config'
import { useActiveRuleSet } from '../../shared/api/useActiveRuleSet'
import { RuleSetUnavailable } from '../../shared/ui/RuleSetUnavailable'
import { apiPost } from '../../shared/api/client'
import { defaultCycle, buildPayload, type CycleState } from './cycle'
import { WorkTable } from './drafts/WorkTable'
import { ComputeStep, ParsedStep, StationStep, WorksheetObjectsReadonly, ZoningStep } from './drafts/Substeps'
import { SentenceInput } from './drafts/SentenceInput'
import { UploadInput } from './drafts/UploadInput'
import { DistancePanel } from './distance/DistancePanel'
import { CycleEditor } from './editor/CycleEditor'
import { useCreateDrafts, workRowsKey } from './drafts/api'
import { DraftDrawer } from './drawer/DraftDrawer'
import { WorksheetRowDrawer } from './drawer/WorksheetRowDrawer'
import { editorContent, isDistanceUnmarked, resetDistanceRows } from './drafts/logic'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { useLevelStore } from '../level-system/store'
import { derive } from '../level-system/logic'
import { buildSaveBody } from './savePayload'
import { useWorksheetWorkspace } from './useWorksheetWorkspace'
import { useRowNarr } from './useRowNarr'
import { DsxUiEntry } from './dsx/DsxUiViewer'
import { StepSection } from './StepSection'
import { useWorkRows } from './drafts/workRowsApi'
import { Trans, useTranslation } from 'react-i18next'

/** 三種輸入（ADR-038 D2）：手動＝下方編輯器；單句＝解析成草稿；整份上傳＝匯入精靈（W5 接進編輯區） */
type InputMode = 'manual' | 'sentence' | 'upload'

// ─── Local types ───────────────────────────────────────────────────────────────
interface WiGroup { id: string; name: string; rowIds: string[] }

// ── [ADR-023 §3.4-4] 使用已下架規則版本的警示徽章 ──────────────────────────────
// 純提示：本工序表基於已下架的 rule-set 版本；值仍為原版回放（正確），只是重新分析時
// 建議改用啟用中版本。只讀後端 status，前端不自行判斷版本新舊（守則）。
// 非 retired（published/draft）或 default_rule_set===null → 不顯示（不誤報）。
function RetiredRuleSetBadge({ drs }: { drs: DefaultRuleSetInfo | null | undefined }) {
  if (!drs || drs.status !== 'retired') return null
  // 只有 <Trans>，不需要 t()
  return (
    <div
      data-testid="worksheet-retired-ruleset-badge"
      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 flex items-start gap-2"
    >
      <span aria-hidden className="mt-0.5">⚠</span>
      <span>
        <Trans
          i18nKey="workbench.wiEditor.retiredBadge"
          values={{ code: drs.code }}
          components={{ code: <span className="font-mono" /> }}
        />
      </span>
    </div>
  )
}

// ─── Main component ────────────────────────────────────────────────────────────
/**
 * ADR-041 §1：工時表頁的步驟 1–4（工作站、輸入、物件歸區、草稿與工時表）。步驟 5、6 時仍掛著（什麼都不畫），
 * 表上的未存檔修改、編輯器內容與右側抽屜才不會因切換步驟而消失。
 */
export function WiWorkbench({ step = 1 }: { step?: WorksheetStep } = {}) {
  const { t, i18n } = useTranslation()
  const { data: me } = useMe()
  const active = useActiveRuleSet()
  const { data: opts, error: optsErr } = useRuleSetOptions(active.data?.code)
  const { data: vocab = [] } = useVocab()
  const rowNarr = useRowNarr()   // 顯示時重算，不入 state（切語言後舊列才會跟著變）
  const activeWs = useWorkspace(s => s.activeWs)
  const save = useSaveWorksheet(activeWs)
  const qc = useQueryClient()
  const { data: wsData } = useWorksheetWorkspace(activeWs)
  // 作業名稱的英文（翻譯記憶，機器翻譯待覆核；ADR-040 D4 V5）
  const { data: textEn } = useTextTranslations(activeWs, i18n.language)
  const { rows, delRow, setRows, totalTmu } = useWiStore()

  // ── existing editor state ──────────────────────────────────────────────────
  const [cur, setCur] = useState<CycleState>(defaultCycle())
  const [tmu, setTmu] = useState<number | null>(null)
  const [tech, setTech] = useState('')
  const [saveMsg, setSaveMsg] = useState('')
  // ADR-035 D10 F7：新列的「作業」（wi_group）名稱；add() 帶入並保留（連續加同一作業的多列）
  const [curWiGroup, setCurWiGroup] = useState('')
  // 已核准／已退役的工時表只能看（要改請另存新版）；editable＝能不能寫入，下面所有寫入鈕都看它
  const status = wsData?.status
  const locked = status === 'approved' || status === 'retired'
  const roleCanEdit = canEdit(me)
  const editable = roleCanEdit && !locked
  const lockedNote = roleCanEdit && locked ? t(`cases.page.locked.${status}`) : undefined
  // ── [ADR-038] 工作區：輸入方式、正在編輯的草稿 ───────────────────────────────
  const [inputMode, setInputMode] = useState<InputMode>('manual')
  const setStep = useWorkspace(s => s.setWorksheetStep)
  // ADR-041 F3：編輯草稿改在右側抽屜（列表不動）；記下正在看的草稿與可切換的順序
  const [drawer, setDrawer] = useState<{ kind: 'draft' | 'row'; id: string; order: string[] } | null>(null)
  // 抽屜裡有未套用（或還在儲存）的修改時要問的話：從表上點別列的「編輯」時先問（ADR-041 §2.2）
  const drawerAsk = useRef<(() => string | null) | null>(null)
  const onDrawerAsk = useCallback((ask: () => string | null) => { drawerAsk.current = ask }, [])
  // 送出後離開了那一列才失敗：抽屜已經不能說，由這裡通知，直到使用者關掉
  const rowFailures = useWorkspace(s => s.rowFailures)
  const failedHere = failuresOf(rowFailures, activeWs)
  const openDrawer = (next: { kind: 'draft' | 'row'; id: string; order: string[] }) => {
    if (drawer?.kind === next.kind && drawer.id === next.id) { setDrawer(next); return }  // 同一列：未套用的修改還在，不能清掉要問的話
    const q = drawer ? drawerAsk.current?.() : null
    if (q && !window.confirm(q)) return
    drawerAsk.current = null
    setDrawer(next)
  }
  const closeDrawer = () => { drawerAsk.current = null; setDrawer(null) }
  // 換工時表時關掉抽屜（避免 PATCH 到上一份工時表的草稿）
  useEffect(() => { setDrawer(null) }, [activeWs])
  const [editorMsg, setEditorMsg] = useState<{ text: string; kind: 'ok' | 'err' } | null>(null)
  const createDrafts = useCreateDrafts(activeWs)

  // ── [D] drag state ──────────────────────────────────────────────────────────
  const [dragIdx, setDragIdx] = useState<number | null>(null)
  const [dragOverIdx, setDragOverIdx] = useState<number | null>(null)

  // ── [D] multi-select ────────────────────────────────────────────────────────
  const [selectedRowIds, setSelectedRowIds] = useState<Set<string>>(new Set())

  // ── [E] WI groups state ────────────────────────────────────────────────────
  const [wiGroups, setWiGroups] = useState<WiGroup[]>([])
  const [wiNameInput, setWiNameInput] = useState('')
  const [expandedWiIds, setExpandedWiIds] = useState<Set<string>>(new Set())
  const [highlightedRowIds, setHighlightedRowIds] = useState<Set<string>>(new Set())


  // 寫入草稿用的 payload（TMU 由 CycleEditor 經後端算好後回報）
  const payload = useMemo(() => (opts ? buildPayload(cur, opts.code) : null), [cur, opts])

  // ADR-035 D10 F7：既有列的 wi_group 名稱清單（去重、非空）→ datalist 重用；避免同義字打錯。
  // 兩個 useMemo 必須在任何 early-return 之前（Rules of Hooks）。
  const wiGroupOptions = useMemo(
    () => Array.from(new Set(rows.map(r => (r.wiGroup || '').trim()).filter(Boolean))),
    [rows],
  )
  // 由 rows.wiGroup 直接推導的作業大綱（讀回「作業」欄；與手動 WI 分組並存）
  const derivedJobOutline = useMemo(() => {
    const order: string[] = []
    const byName = new Map<string, Row[]>()
    for (const r of rows) {
      const name = (r.wiGroup || '').trim()
      if (!name) continue
      if (!byName.has(name)) { byName.set(name, []); order.push(name) }
      byName.get(name)!.push(r)
    }
    return order.map(name => ({ name, rows: byName.get(name)! }))
  }, [rows])

  // 錯誤態必須與載入態可分（否則設定錯誤會永遠停在 spinner）
  const ruleSetErr = active.error ?? optsErr
  // 步驟 4 各分區的待處理數（後端讀取時算的檢查為準，ADR-041 §3.4）
  const { data: work } = useWorkRows(activeWs, editable)
  // 只為了在表或 Level 有未存檔修改時重繪（hasUnsaved 看這三個來源）
  useWiStore(s => s.dirty)
  useWiStore(s => s.levelBaseline)
  useLevelStore(s => s.levelMap)
  const workItems = Array.isArray(work?.items) ? work!.items : []
  const step4 = {
    confirm: workItems.filter(r => r.kind === 'draft').length,
    // 已寫入的列沒距離：後端的檢查，或（需要距離檢查的工時表）表上還沒標距離狀態的列，取大者
    distance: Math.max(
      workItems.filter(r => r.kind === 'row' && r.issues.some(i => i.code === 'distance_missing')).length,
      wsData?.distance_check_required ? rows.filter(isDistanceUnmarked).length : 0),
    unsaved: useWiStore.getState().hasUnsaved(),
  }

  if (ruleSetErr) return <div className="bg-white rounded-xl border p-6"><RuleSetUnavailable error={ruleSetErr} /></div>
  if (!opts) return <div className="bg-white rounded-xl border p-6 text-slate-500">{t('workbench.loadingRuleSet')}</div>

  // ── helpers ───────────────────────────────────────────────────────────────
  const set = (patch: Partial<CycleState>) => setCur(c => ({ ...c, ...patch }))

  // ── [D] DnD handlers ───────────────────────────────────────────────────────
  function onDragStart(idx: number, e: React.DragEvent) {
    setDragIdx(idx)
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', String(idx))
  }
  function onDragOver(idx: number, e: React.DragEvent) {
    e.preventDefault()
    setDragOverIdx(idx)
  }
  function onDrop(idx: number, e: React.DragEvent) {
    e.preventDefault()
    if (dragIdx !== null && dragIdx !== idx) {
      const arr = [...rows]
      const [item] = arr.splice(dragIdx, 1)
      arr.splice(idx, 0, item)
      setRows(arr)
    }
    setDragIdx(null)
    setDragOverIdx(null)
  }
  function onDragEnd() { setDragIdx(null); setDragOverIdx(null) }

  // ── helper: update individual row ──────────────────────────────────────────
  function updateRow(id: string, patch: Partial<Row>) {
    setRows(rows.map(r => r.id === id ? { ...r, ...patch } : r))
  }

  // ── [D-2] toggle row selection ─────────────────────────────────────────────
  function toggleSelect(id: string) {
    const next = new Set(selectedRowIds)
    if (next.has(id)) next.delete(id); else next.add(id)
    setSelectedRowIds(next)
  }

  // ── [E] WI group handlers ──────────────────────────────────────────────────
  function addToWi() {
    if (selectedRowIds.size === 0 || !wiNameInput.trim()) return
    setWiGroups(g => [...g, { id: crypto.randomUUID(), name: wiNameInput.trim(), rowIds: [...selectedRowIds] }])
    setSelectedRowIds(new Set())
    setWiNameInput('')
  }
  function toggleWiExpand(id: string) {
    const n = new Set(expandedWiIds)
    if (n.has(id)) n.delete(id); else n.add(id)
    setExpandedWiIds(n)
  }
  function selectWiGroup(group: WiGroup) {
    setHighlightedRowIds(new Set(group.rowIds))
  }
  function deleteWiGroup(id: string) {
    setWiGroups(g => g.filter(w => w.id !== id))
    setHighlightedRowIds(new Set())
  }
  function wiGroupTmu(group: WiGroup): number {
    // ADR-020：SIMO 標記列（simoGroup 非空）貢獻 0，其餘 Σ(tmu × freq)
    return rows.filter(r => group.rowIds.includes(r.id) && !(r.simoGroup || '').trim())
      .reduce((sum, r) => sum + (r.tmu * (r.freq || 1)), 0)
  }

  // ── existing add/save functions ────────────────────────────────────────────
  // ADR-038 D2：手動新增也進編輯區（確認後「寫入工時表」才落盤）。修改既有草稿在右側抽屜（ADR-041 F3）。
  // 作業名稱（wi_group）不清空，連續加同一作業的多列免重打。
  async function add() {
    if (tmu == null || !payload || !activeWs) return
    const content = editorContent({
      cycle: payload, handCode: cur.handCode, freq: cur.freq, nv: cur.nv, wiGroup: curWiGroup,
    })
    setEditorMsg(null)
    try {
      await createDrafts.mutateAsync([{ content }])
      setEditorMsg({ text: t('workbench.drafts.added'), kind: 'ok' })
    } catch (e) {
      setEditorMsg({ text: resolveErrorMessage(e, i18n), kind: 'err' })
    }
  }

  async function saveAsTemplate() {
    if (!opts) return
    const name = window.prompt(t('workbench.wiEditor.templateNamePrompt')); if (!name) return
    const kw = window.prompt(t('workbench.wiEditor.templateKeywordsPrompt'), '') || ''
    try {
      await apiPost('/api/v2/motion-templates', {
        name_zh: name, seq_kind: cur.seq,
        keywords: kw.split(/[,，]/).map(s => s.trim()).filter(Boolean), cycle_template: buildPayload(cur, opts.code),
      })
      qc.invalidateQueries({ queryKey: ['templates'] })
      setSaveMsg(t('workbench.wiEditor.templateSaved', { name }))
    } catch (e) { setSaveMsg(t('workbench.wiEditor.templateSaveFailed', { message: (e as Error).message })) }
  }

  async function doSave() {
    setSaveMsg(t('workbench.wiEditor.saving'))
    const lv = useLevelStore.getState()
    const d = derive(rows, lv.levelMap, lv.groupMeta, rowNarr)
    const baseRevision = useWiStore.getState().revisionNo
    const body = buildSaveBody(rows, d, baseRevision)
    // 存檔進行中使用者又改了距離狀態的列，旗標要留著（下次存檔再送）
    const distanceSent = new Set(rows.filter(r => r.distanceStatusChanged).map(r => r.id))
    try {
      const res = await save.mutateAsync(body)
      if (typeof res.revision_no === 'number') {
        useWiStore.getState().setRevisionMeta({
          revisionNo: res.revision_no,
          contentHash: res.content_hash ?? null,
        })
      }
      // 存檔成功＝表與 level 都已存（讀回的資料若結構相同，hydrate 不會重跑，所以這裡明確清除）
      useWiStore.getState().markClean(distanceSent)
      qc.invalidateQueries({ queryKey: ['wi-preview'] })
      qc.invalidateQueries({ queryKey: ['versions'] })
      qc.invalidateQueries({ queryKey: ['worksheet', activeWs] })
      qc.invalidateQueries({ queryKey: workRowsKey(activeWs) })  // 步驟 4 的檢查跟著存檔後的內容
      const savedMsg = t('workbench.wiEditor.saved', {
        rows: res.rows.length,
        tmu: res.total_tmu,
        seconds: (res.total_tmu * TMU_SEC).toFixed(2),
        rev: res.revision_no ?? '?',
      })
      // ADR-038 D6（W7b）：已確認的距離，改了距離輸入就被後端退回未標示 → 提示使用者
      const reset = resetDistanceRows(rows, res.rows as Array<{ wi_row_id: string; distance_status?: string | null }>)
      setSaveMsg(reset.length ? `${savedMsg} ${t('workbench.drafts.distanceReset', { count: reset.length })}` : savedMsg)
    } catch (e) {
      const err = e as Error & { code?: string | null; humanMessage?: string; status?: number }
      if (err.status === 409 && err.code === 'WORKSHEET_REVISION_CONFLICT') {
        setSaveMsg(t('workbench.wiEditor.saveConflict'))
        qc.invalidateQueries({ queryKey: ['worksheet', activeWs] })
      } else {
        setSaveMsg(t('workbench.wiEditor.saveFailed', { message: err.humanMessage || err.message }))
      }
    }
  }

  // ADR-035 D10 F7：由 rows.wiGroup 直接推導的作業大綱（讀回「作業」欄；與手動 WI 分組並存）
  // ADR-035 D10 F7：由 rows.wiGroup 直接推導的作業大綱（讀回「作業」欄；與手動 WI 分組並存）
  const total = totalTmu()


  // ── render ─────────────────────────────────────────────────────────────────
  return (
    // 抽屜開著時，寬畫面把內容讓出抽屜的寬度：列表不被蓋住、也不跳位（ADR-041 §2.2）
    <div className={`space-y-4 ${drawer ? 'xl:pr-[42rem]' : ''}`}>

      {/* ═══ [ADR-023 §3.4-4] 下架規則版本警示（工序表情境頂部）═══ */}
      {step <= 4 && <RetiredRuleSetBadge drs={wsData?.default_rule_set} />}
      {lockedNote && (step === 3 || step === 4) && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800" data-testid="ws-locked-note-top">{lockedNote}</p>
      )}

      {failedHere.length > 0 && (
        // 固定在畫面左下、抽屜（z-40）之上：捲動、窄螢幕都看得到；離底部留出抽屜底部按鈕的高度
        <div role="alert" data-testid="ws-apply-failed"
          className="fixed bottom-16 left-4 right-4 z-[45] flex max-w-xl items-start gap-3 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800 shadow-lg">
          <div className="max-h-32 flex-1 overflow-y-auto">{failedHere.map((f, i) => (
            <p key={i}>{t('workbench.drawer.applyFailedAway', { n: f.position, reason: f.reason })}</p>))}</div>
          <button type="button" className="rounded border border-red-300 bg-white px-2 py-0.5 text-xs" data-testid="ws-apply-failed-close"
            onClick={() => useWorkspace.getState().clearRowFailures(activeWs)}>{t('workbench.drawer.close')}</button>
        </div>
      )}

      {/* 右側抽屜不隨步驟卸載：切步驟不會悄悄丟掉沒套用的修改（關閉、切列時才問） */}
      {activeWs && drawer?.kind === 'draft' && (
        <DraftDrawer worksheetId={activeWs} order={drawer.order} draftId={drawer.id} editable={editable}
          onNavigate={id => setDrawer(s => (s ? { ...s, id } : s))} onClose={closeDrawer} onLeaveAskChange={onDrawerAsk}
          onApplyFailed={f => useWorkspace.getState().addRowFailure({ ws: activeWs, ...f })} />
      )}
      {activeWs && drawer?.kind === 'row' && (
        <WorksheetRowDrawer worksheetId={activeWs} order={drawer.order} rowId={drawer.id} editable={editable}
          onNavigate={id => setDrawer(s => (s ? { ...s, id } : s))} onClose={closeDrawer} onLeaveAskChange={onDrawerAsk} />
      )}
      {/* ═══ ADR-041 步驟 1：工作站（DSX 調整畫面、擷取設置、歷史版本）═══ */}
      {step === 1 && activeWs && <StationStep worksheetId={activeWs} editable={roleCanEdit} lockedNote={lockedNote} />}

      {/* ═══ ADR-041 步驟 3：物件歸區（歸區後自動算 A、B）═══ */}
      {step === 3 && activeWs && (<>
        <ZoningStep worksheetId={activeWs} editable={editable} onGoStation={() => setStep(1)} />
        <WorksheetObjectsReadonly worksheetId={activeWs} />
        <ComputeStep worksheetId={activeWs} editable={editable} onDone={() => setStep(4)} />
      </>)}

      {/* ═══ ADR-041 步驟 2：輸入（手填／單句／整份上傳）；編輯器一直掛著，切步驟不遺失內容 ═══ */}
      <div className={`bg-white rounded-xl border p-4 space-y-3 ${step === 2 ? '' : 'hidden'}`} data-testid="step-input-panel">

        {/* [ADR-038 D2] 三種輸入：手動（下方編輯器）／單句／整份上傳；產出都進編輯區 */}
        {editable && (
          <div className="flex flex-wrap items-center gap-1" role="tablist" data-testid="input-modes">
            <span className="text-sm text-slate-500 mr-1">{t('workbench.drafts.inputLabel')}</span>
            {(['manual', 'sentence', 'upload'] as const).map(m => (
              <button key={m} type="button" role="tab" aria-selected={inputMode === m} data-testid={`input-mode-${m}`}
                onClick={() => setInputMode(m)}
                className={`px-2.5 py-1 text-sm rounded border ${inputMode === m ? 'bg-slate-800 text-white' : 'bg-white'}`}>
                {t(`workbench.drafts.mode.${m}`)}
              </button>
            ))}
          </div>
        )}
        {editable && inputMode === 'sentence' && activeWs && (
          <SentenceInput worksheetId={activeWs} wiGroup={curWiGroup} />
        )}
        {editable && inputMode === 'upload' && activeWs && (
          // 解析與寫入都用這份工時表的規則版本（建 job 時後端也會驗）
          <UploadInput worksheetId={activeWs} ruleSetCode={wsData?.default_rule_set?.code ?? opts.code} />
        )}

        {/* 手動編輯器只在「手動」分頁顯示（單句、整份上傳不顯示）；唯讀時也顯示（停用），內容一直掛著不遺失 */}
        <div className={editable && inputMode !== 'manual' ? 'hidden' : 'space-y-3'} data-testid="manual-editor">
        {/* ADR-040 V4：交錯句型列＋摘要列（舊「MOST 工作台」的版面）；格位內容仍由下方格位視窗編輯 */}
        <h2 className="font-semibold">{t('workbench.wiEditor.editorTitle')}</h2>
        <CycleEditor cur={cur} setCur={setCur} opts={opts} vocab={vocab} editable={editable}
          onTmu={(v, line) => { setTmu(v); setTech(line) }} />

        {/* Tech line + TMU + controls */}
        <div className="flex flex-wrap items-center gap-3 pt-2 border-t text-sm">
          <span className="text-slate-500">{t('workbench.wiEditor.simoLabel')}</span>
          <input className="border rounded w-20 px-1 py-0.5" value={cur.simoGroup}
            onChange={e => set({ simoGroup: e.target.value })} placeholder={t('workbench.wiEditor.simoPlaceholder')} />
          {/* ADR-035 D10 F7：作業（wi_group）名稱——新列帶此值；datalist 供重用既有作業名 */}
          <span className="text-slate-500">{t('workbench.wiEditor.jobLabel')}</span>
          <input className="border rounded w-40 px-1 py-0.5" value={curWiGroup}
            list="wi-group-options" maxLength={200} data-testid="editor-wi-group"
            onChange={e => setCurWiGroup(e.target.value)} placeholder={t('workbench.wiEditor.jobPlaceholder')} />
          <datalist id="wi-group-options">
            {wiGroupOptions.map(name => <option key={name} value={name} />)}
          </datalist>
          <span className="ml-auto">
            <Trans
              i18nKey="workbench.wiEditor.rowTmu"
              values={{ tmu: tmu ?? '—', seconds: tmu != null ? (tmu * TMU_SEC).toFixed(2) : '—' }}
              components={{ tmu: <b className="text-sky-700 text-lg" /> }}
            />
          </span>
          {editable && <button onClick={saveAsTemplate} className="px-2 py-1.5 border rounded">{t('workbench.wiEditor.saveAsTemplate')}</button>}
          <button disabled={!editable || tmu == null || createDrafts.isPending} onClick={add}
            data-testid="editor-add" title={lockedNote ?? (roleCanEdit ? undefined : t('workbench.wiEditor.noEditPermission'))}
            className="px-3 py-1.5 bg-blue-600 text-white rounded-lg disabled:opacity-40">
            {t('workbench.drafts.addToDrafts')}
          </button>
        </div>
        {editorMsg && (
          <p role="status" data-testid="editor-msg"
            className={`text-xs ${editorMsg.kind === 'ok' ? 'text-emerald-700' : 'text-red-600'}`}>{editorMsg.text}</p>
        )}
        </div>
        {!roleCanEdit && <p className="text-xs text-amber-600">{t('workbench.wiEditor.noEditPermission')}</p>}
        {lockedNote && <p className="text-xs text-amber-700" data-testid="ws-locked-note">{lockedNote}</p>}
      </div>
      {/* 步驟 2 下方只顯示這次輸入產生的列與解析結果（ADR-041 §2.4），整張表在步驟 4 */}
      {step === 2 && activeWs && <ParsedStep worksheetId={activeWs} />}

      {/* ═══ ADR-041 步驟 4：草稿與工時表（分成四個可收合的分區；有事要做的區自動展開）═══ */}
      {step === 4 && (<>
      <StepSection id="confirm" scope={activeWs} title={t('cases.section.confirm')} hint={t('cases.section.confirmHint')}
        count={step4.confirm} attention={step4.confirm > 0} defaultOpen>
      {activeWs && (
        <WorkTable
          worksheetId={activeWs}
          editable={editable}
          editingId={drawer?.id ?? null}
          onEdit={(d, order) => openDrawer({ kind: 'draft', id: d.id, order })}
          onEditRow={(id, order) => openDrawer({ kind: 'row', id, order })}
          onCloseEdit={() => setDrawer(null)}
          onCommitted={() => setDrawer(s => (s?.kind === 'draft' ? null : s))}
        />
      )}
      </StepSection>

      {/* ═══ [ADR-038 D5] 區域與距離：已寫入的列改了位置後，在這裡重算並套用 ═══ */}
      <StepSection id="distance" scope={activeWs} title={t('cases.section.distance')} hint={t('cases.section.distanceHint')}
        count={step4.distance} attention={step4.distance > 0}>
      {activeWs && <DistancePanel key={activeWs} worksheetId={activeWs} editable={editable} admin={isAdmin(me)}
        checkRequired={!!wsData?.distance_check_required} />}
      </StepSection>

      {/* ═══ 已寫入的工時表（排序、頻率、刪除、儲存）═══ */}
      <StepSection id="table" scope={activeWs} title={t('cases.section.table', { count: rows.length })} hint={t('cases.section.tableHint')}
        attention={step4.unsaved} countable={false}>
      <div className="bg-white rounded-xl border p-4">
        <div className="flex items-center justify-between mb-2">
          <div className="flex items-center gap-3">
            <h2 className="font-semibold">{t('workbench.wiEditor.worksheetTitle')}</h2>
            {/* DSX 3D 擺放介面入口：內部／工程用，非正式功能，故用低調樣式跟主要
                動作按鈕區隔。見 DsxUiViewer.tsx 檔頭註——單一觀看者限制反映在開啟前
                的確認對話框裡，不在這裡處理。
                editable 門檻：這會搶走唯一的 WebRTC 觀看者名額，不該讓最低權限的人
                （包含唯讀模式下看歷史版工時表的 viewer）有能力把正在工作的人踢下線——
                後端端點維持 current_user 不用改（純讀取，
                升級門檻換不到實質保護）。 */}
            {editable && <DsxUiEntry />}
          </div>
          <div className="text-sm">
            <Trans
              i18nKey="workbench.wiEditor.totalTmu"
              values={{ tmu: total, seconds: (total * TMU_SEC).toFixed(2) }}
              components={{ tmu: <b className="text-emerald-600 text-lg" />, sec: <b className="text-emerald-600" /> }}
            />
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-slate-100 text-left">
                {/* D-1 drag handle */}
                <th className="p-1 w-6 text-center"></th>
                {/* D-2 checkbox */}
                <th className="p-1 w-7 text-center">
                  <input type="checkbox"
                    checked={rows.length > 0 && rows.every(r => selectedRowIds.has(r.id))}
                    onChange={e => {
                      if (e.target.checked) setSelectedRowIds(new Set(rows.map(r => r.id)))
                      else setSelectedRowIds(new Set())
                    }} />
                </th>
                <th className="p-1">#</th>
                <th className="p-1">{t('workbench.wiEditor.colHand')}</th>
                <th className="p-1">{t('workbench.wiEditor.colNarrative')}</th>
                <th className="p-1">{t('workbench.wiEditor.colJob')}</th>
                <th className="p-1">Base TMU</th>
                {/* D-3 freq input */}
                <th className="p-1">{t('workbench.wiEditor.colFreq')}</th>
                <th className="p-1">Eff TMU</th>
                <th className="p-1">{t('workbench.wiEditor.colCt')}</th>
                {/* D-4 simo checkbox */}
                <th className="p-1">SIMO</th>
                {/* D-5 納入TMU */}
                <th className="p-1">{t('workbench.wiEditor.colIncluded')}</th>
                <th className="p-1"></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => {
                const effTmu = r.tmu != null ? r.tmu * (r.freq || 1) : null
                const ctSec = effTmu != null ? (effTmu * TMU_SEC).toFixed(2) : '—'
                const isSimo = (r.simoGroup || '').trim() !== ''
                const isDragging = dragIdx === i
                const isOver = dragOverIdx === i
                const isSelected = selectedRowIds.has(r.id)
                const isHighlighted = highlightedRowIds.has(r.id)
                const rowCls = [
                  'border-t',
                  isDragging ? 'opacity-40' : '',
                  isOver ? 'border-t-2 border-t-sky-400' : '',
                  isSelected ? 'bg-blue-50' : '',
                  isHighlighted ? 'bg-amber-50' : '',
                ].filter(Boolean).join(' ')
                return (
                  <tr key={r.id} className={rowCls}
                    onDragOver={e => onDragOver(i, e)}
                    onDrop={e => onDrop(i, e)}>
                    {/* D-1 drag handle */}
                    <td className="p-1 text-center">
                      <span
                        className="cursor-grab text-slate-400 hover:text-slate-600 select-none text-base leading-none"
                        draggable
                        onDragStart={e => onDragStart(i, e)}
                        onDragEnd={onDragEnd}
                        title={t('workbench.wiEditor.dragTitle')}
                      >⠿</span>
                    </td>
                    {/* D-2 checkbox */}
                    <td className="p-1 text-center">
                      <input type="checkbox" checked={isSelected}
                        onChange={() => toggleSelect(r.id)} />
                    </td>
                    <td className="p-1">{i + 1}</td>
                    <td className="p-1">{r.handCode || '—'}</td>
                    <td className="p-1 max-w-xs truncate"
                      title={r.sourceText ? t('workbench.workRows.group.source', { text: r.sourceText }) : undefined}>{rowNarr(r)}</td>
                    {/* ADR-035 D10 F7：作業（wi_group）欄——可直接編輯，共用同一 datalist */}
                    <td className="p-1">
                      <input className="border rounded w-36 px-1 py-0.5 text-xs" value={r.wiGroup ?? ''}
                        list="wi-group-options" maxLength={200} disabled={!editable}
                        data-testid={`row-wi-group-${r.id}`}
                        placeholder={t('workbench.wiEditor.jobPlaceholder')}
                        title={textEn?.get(r.wiGroup ?? '')?.target_text ?? undefined}
                        onChange={e => updateRow(r.id, { wiGroup: e.target.value.trim() || null })} />
                    </td>
                    <td className="p-1"><b>{r.tmu}</b></td>
                    {/* D-3 freq input */}
                    <td className="p-1">
                      <input type="number" min={1}
                        className="border rounded w-14 px-1 py-0.5 text-center"
                        value={r.freq}
                        onChange={e => {
                          const v = parseInt(e.target.value) || 1
                          updateRow(r.id, { freq: v, seconds: r.tmu * v * TMU_SEC })
                        }}
                        disabled={!editable} />
                    </td>
                    <td className="p-1"><b className="text-blue-700">{effTmu ?? '—'}</b></td>
                    <td className="p-1">{ctSec}</td>
                    {/* D-4 simo checkbox */}
                    <td className="p-1 text-center">
                      <input type="checkbox" checked={isSimo}
                        disabled={!editable}
                        onChange={e => updateRow(r.id, { simoGroup: e.target.checked ? 'simo-1' : '' })}
                        title={r.simoGroup || undefined} />
                    </td>
                    {/* D-5 納入TMU */}
                    <td className="p-1 text-right">
                      {isSimo
                        ? <span className="line-through text-slate-400">0</span>
                        : <span>{effTmu ?? '—'}</span>
                      }
                    </td>
                    <td className="p-1">
                      {editable && (
                        <button className="text-red-600 underline" onClick={() => {
                          delRow(r.id)
                          const n = new Set(selectedRowIds); n.delete(r.id); setSelectedRowIds(n)
                          const h = new Set(highlightedRowIds); h.delete(r.id); setHighlightedRowIds(h)
                        }}>{t('workbench.wiEditor.rowDelete')}</button>
                      )}
                    </td>
                  </tr>
                )
              })}
              {rows.length === 0 && (
                <tr><td colSpan={13} className="p-3 text-slate-400">{t('workbench.wiEditor.noRows')}</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {/* [E-1] Floating action bar */}
        {selectedRowIds.size > 0 && (
          <div className="mt-3 p-3 bg-blue-50 border border-blue-200 rounded-lg flex flex-wrap items-center gap-3">
            <span className="text-sm text-blue-700 font-medium">{t('workbench.wiEditor.selectedActions', { count: selectedRowIds.size })}</span>
            <span className="text-sm text-slate-500">{t('workbench.wiEditor.wiNameLabel')}</span>
            <input
              className="border rounded px-2 py-1 text-sm flex-1 min-w-0"
              placeholder={t('workbench.wiEditor.wiNamePlaceholder')}
              value={wiNameInput}
              onChange={e => setWiNameInput(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') addToWi() }}
            />
            <button
              onClick={addToWi}
              disabled={!wiNameInput.trim()}
              className="px-3 py-1.5 bg-blue-600 text-white text-sm rounded disabled:opacity-40 shrink-0"
            >{t('workbench.wiEditor.addToWi')}</button>
            <button onClick={() => setSelectedRowIds(new Set())}
              className="text-xs text-slate-500 underline shrink-0">{t('workbench.wiEditor.clearSelection')}</button>
          </div>
        )}

        <div className="flex gap-2 mt-3 items-center">
          <button disabled={!editable || !rows.length || save.isPending} onClick={doSave}
            className="px-3 py-1.5 bg-emerald-600 text-white rounded-lg disabled:opacity-40">{t('workbench.wiEditor.save')}</button>
          <span className="text-xs text-slate-500">{saveMsg}</span>
        </div>
      </div>

      </StepSection>

      {/* ═══ 作業分組（作業大綱與手動 WI 分組）═══ */}
      <StepSection id="outline" scope={activeWs} title={t('cases.section.outline')} hint={t('cases.section.outlineHint')} attention={false} countable={false}>
      {derivedJobOutline.length === 0 && wiGroups.length === 0 && (
        <p className="text-sm text-slate-500">{t('cases.section.outlineEmpty')}</p>
      )}
      {/* ═══ [ADR-035 D10 F7] 作業大綱（由 rows.wiGroup 推導）═══ */}
      {derivedJobOutline.length > 0 && (
        <div className="bg-white rounded-xl border p-4" data-testid="job-outline">
          <h2 className="font-semibold mb-2">{t('workbench.wiEditor.jobOutlineTitle', { count: derivedJobOutline.length })}</h2>
          <div className="space-y-1">
            {derivedJobOutline.map(job => (
              <div key={job.name} className="flex items-center gap-3 px-3 py-1.5 border rounded-lg text-sm" data-testid="job-outline-row">
                <span className="font-medium flex-1 truncate" title={job.name}>
                  {job.name}
                  {textEn?.get(job.name)?.target_text && (
                    <span className="block text-xs font-normal text-slate-500 truncate" data-testid="job-outline-en">
                      {textEn.get(job.name)!.target_text}
                      {textEn.get(job.name)!.state !== 'reviewed' && (
                        <span className="ml-1 rounded bg-amber-50 px-1 text-[10px] text-amber-700">
                          {t(`workbench.wiEditor.textState.${textEn.get(job.name)!.state}`)}
                        </span>
                      )}
                    </span>
                  )}
                </span>
                <span className="text-xs text-slate-500 shrink-0">{t('workbench.wiEditor.groupActions', { count: job.rows.length })}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ═══ [E-2] WI Outline ═══ */}
      {wiGroups.length > 0 && (
        <div className="bg-white rounded-xl border p-4">
          <div className="flex items-center justify-between mb-3">
            <h2 className="font-semibold">{t('workbench.wiEditor.outlineTitle', { count: wiGroups.length })}</h2>
          </div>
          <div className="space-y-2">
            {wiGroups.map(group => {
              const grpTmu = wiGroupTmu(group)
              const isExpanded = expandedWiIds.has(group.id)
              const groupRows = rows.filter(r => group.rowIds.includes(r.id))
              return (
                <div key={group.id}
                  className="border rounded-lg overflow-hidden hover:shadow-sm transition-shadow">
                  {/* WI group header */}
                  <div
                    className="flex items-center gap-3 px-3 py-2 bg-slate-50 cursor-pointer select-none"
                    onClick={() => { selectWiGroup(group); toggleWiExpand(group.id) }}
                  >
                    <span className="text-slate-400 text-lg leading-none">{isExpanded ? '▾' : '▸'}</span>
                    <span className="font-medium text-sm flex-1 truncate">{group.name}</span>
                    <span className="text-xs text-slate-500 shrink-0">{t('workbench.wiEditor.groupActions', { count: group.rowIds.length })}</span>
                    <span className="text-sm shrink-0">
                      <b className="text-blue-700">{grpTmu.toFixed(1)}</b>
                      <span className="text-slate-400"> TMU ≈ </span>
                      <b className="text-emerald-600">{(grpTmu * TMU_SEC).toFixed(3)}</b>
                      <span className="text-slate-400">{t('workbench.wiEditor.seconds')}</span>
                    </span>
                    <button
                      onClick={e => { e.stopPropagation(); deleteWiGroup(group.id) }}
                      className="text-red-400 hover:text-red-600 text-xs ml-2 shrink-0"
                    >{t('workbench.wiEditor.groupDelete')}</button>
                  </div>
                  {/* Expanded: list action rows */}
                  {isExpanded && (
                    <div className="divide-y">
                      {groupRows.length === 0 && (
                        <div className="px-3 py-2 text-xs text-slate-400">{t('workbench.wiEditor.allDeleted')}</div>
                      )}
                      {groupRows.map((r, idx) => (
                        <div key={r.id} className="flex items-center gap-3 px-4 py-1.5 text-sm hover:bg-slate-50">
                          <span className="text-xs text-slate-400 w-5 shrink-0">{idx + 1}.</span>
                          <span className="text-xs text-slate-500 shrink-0">{r.handCode || '—'}</span>
                          <span className="flex-1 truncate text-xs">{rowNarr(r)}</span>
                          <span className="text-xs text-blue-600 shrink-0">{r.tmu} TMU</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}

      </StepSection>
      </>)}


    </div>
  )
}
