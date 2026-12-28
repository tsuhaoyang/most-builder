// Cases page — G-01 案件清單 + G-02 詳情面板 (L-04 SOP tab 取代)
// ADR-039 U4：核准、退役、匯出、簽核歷程移到工時表頁步驟 4，清單只留檢視與打開
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe, canEdit, canPublish } from '../../shared/auth/useMe'
import { useWorkspace, type ActiveCaseMeta } from '../../shared/workspace'
import { StatusBadge } from './status'
import { NewCaseModal } from './NewCaseModal'
import { openWorksheet } from './open'
import {
  useCases,
  type CaseOut,
  type CaseStatus,
  type CaseVersionBrief,
} from './api'

// ─── Constants ────────────────────────────────────────────────────────────────

// 狀態文字共用 `./status` 的 `status.*`（ADR-032 Phase A 第 4 批）；此處只留篩選頁籤的順序。
const STATUS_TABS: { value: CaseStatus; labelKey: string }[] = [
  { value: '', labelKey: 'cases.filterAll' },
  { value: 'draft', labelKey: 'status.draft' },
  { value: 'approved', labelKey: 'status.approved' },
  { value: 'retired', labelKey: 'status.retired' },
]


// ─── Sub-components ───────────────────────────────────────────────────────────
// StatusBadge 抽至 ./status（WorksheetPage 共用，ADR-021 Phase 3）

/**
 * 代表版（最新版）的版本摘要。後端 `versions[]` 必含代表版；
 * 若某案件歷史為空（僅平面欄位可用）則由平面欄位還原，語意等價。
 */
function repVersionOf(item: CaseOut): CaseVersionBrief {
  const found = item.versions.find((v) => v.process_version_id === item.process_version_id)
  return (
    found ?? {
      process_version_id: item.process_version_id,
      worksheet_id: item.worksheet_id,
      version_no: item.version_no,
      status: item.status,
      total_tmu: item.total_tmu,
      created_at: item.created_at,
      approved_at: item.approved_at,
    }
  )
}

const fmtDate = (iso: string, locale: string) => new Date(iso).toLocaleDateString(locale)

interface CaseItemProps {
  item: CaseOut
  /** 此案件被選取（右側詳情正顯示它的某一版） */
  selected: boolean
  expanded: boolean
  /** 目前檢視版本的 process_version_id（未選取此案件時為 null） */
  viewingVersionId: string | null
  onSelect: () => void
  onToggleExpand: () => void
  onSelectVersion: (v: CaseVersionBrief) => void
  /** approver 以上：清單加「擁有者」（ADR-047 5b：他們看得到所有人的草稿，要分得出是誰的） */
  showOwner?: boolean
  /** 點「編輯區還有 N 列沒寫入」直接打開這份工時表的步驟 4 */
  onOpenTodo?: () => void
}

/**
 * 一列＝一個**案件**（非一版，守則 §6/§7-2）。
 * 摘要顯示代表版；version_count > 1 時給「N 版」徽章＋展開鈕，展開後可點選歷史版。
 */
function CaseItem({
  item, selected, expanded, viewingVersionId, onSelect, onToggleExpand, onSelectVersion, showOwner, onOpenTodo,
}: CaseItemProps) {
  const { t, i18n } = useTranslation()
  const multi = item.version_count > 1
  return (
    <div
      className={`border-b ${
        selected ? 'bg-sky-50 border-l-2 border-l-sky-500' : 'border-l-2 border-l-transparent'
      }`}
      data-testid="case-row"
    >
      <div className="flex items-stretch">
        <button onClick={onSelect} className="flex-1 min-w-0 text-left px-3 py-2.5 hover:bg-slate-100/60 transition-colors">
          <div className="flex items-start justify-between gap-2">
            {/* ADR-039 D3：一列＝一個 SKU＋線別；線別空白＝預設線別。process_name 後端就是 SKU 名稱（cases_service） */}
            <span className="font-medium text-sm text-slate-800 leading-tight truncate flex-1" data-testid="case-row-sku">
              {item.process_name}
            </span>
            <StatusBadge status={item.status} />
          </div>
          <div className="mt-0.5 text-xs text-slate-600 truncate" data-testid="case-row-line">
            {t('cases.item.line', { line: item.model_label || t('cases.item.defaultLine') })}
          </div>
          <div className="mt-0.5 text-xs text-slate-500 truncate">{item.product_name}</div>
          {showOwner && (
            <div className="mt-0.5 text-xs text-slate-500 truncate" data-testid="case-row-owner">
              {t('cases.item.owner', { owner: item.owner_employee_no || t('cases.item.ownerNone') })}
            </div>
          )}
          {/* 待辦（ADR-039 D3）：編輯區沒寫入的列、開了距離檢查時未標距離的列 */}
          {((item.open_draft_count ?? 0) > 0 || (item.unmarked_count ?? 0) > 0) && (
            <div className="mt-0.5 flex flex-wrap gap-2 text-xs" data-testid="case-row-todo">
              {(item.open_draft_count ?? 0) > 0 && (
                <span role="link" tabIndex={0} className="text-sky-700 underline cursor-pointer" data-testid="case-row-todo-drafts"
                  onClick={(e) => { e.stopPropagation(); onOpenTodo?.() }}
                  onKeyDown={(e) => { if (e.key === 'Enter') { e.stopPropagation(); onOpenTodo?.() } }}>
                  {t('cases.page.todoDrafts', { count: item.open_draft_count })}
                </span>
              )}
              {(item.unmarked_count ?? 0) > 0 && <span className="text-red-600">{t('cases.page.todoDistance', { count: item.unmarked_count })}</span>}
            </div>
          )}
          <div className="mt-0.5 flex items-center gap-2 text-xs text-slate-400">
            <span>{t('cases.item.latestVersion', { version: item.version_no })}</span>
            {item.total_tmu != null && (
              <span className="text-emerald-600 font-medium">{item.total_tmu} TMU</span>
            )}
            {multi && (
              <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 font-medium">
                {t('cases.item.versionCount', { count: item.version_count })}
              </span>
            )}
          </div>
        </button>
        {multi && (
          <button
            onClick={onToggleExpand}
            aria-expanded={expanded}
            aria-label={t(expanded ? 'cases.item.collapseVersions' : 'cases.item.expandVersions')}
            title={t(expanded ? 'cases.item.collapseVersions' : 'cases.item.expandVersions')}
            className="px-2 text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
          >
            {expanded ? '▾' : '▸'}
          </button>
        )}
      </div>

      {multi && expanded && (
        <ul className="bg-slate-50/80 border-t" data-testid="case-versions">
          {item.versions.map((v) => {
            const isViewing = selected && viewingVersionId === v.process_version_id
            const isLatest = v.process_version_id === item.process_version_id
            return (
              <li key={v.process_version_id}>
                <button
                  onClick={() => onSelectVersion(v)}
                  className={`w-full flex items-center gap-2 pl-6 pr-3 py-1.5 text-xs text-left hover:bg-slate-100 transition-colors ${
                    isViewing ? 'bg-sky-100/70 font-medium' : ''
                  }`}
                >
                  <span className="text-slate-700 w-12 shrink-0">{v.version_no}</span>
                  <StatusBadge status={v.status} />
                  <span className="text-emerald-600 w-20 shrink-0">
                    {v.total_tmu != null ? `${v.total_tmu} TMU` : '—'}
                  </span>
                  {showOwner && <span className="text-slate-500 truncate" data-testid="case-version-owner">{v.owner_employee_no || t('cases.item.ownerNone')}</span>}
                  <span className="text-slate-400 flex-1 text-right truncate">{fmtDate(v.created_at, i18n.language)}</span>
                  {isLatest && <span className="text-sky-600 shrink-0">{t('cases.item.latest')}</span>}
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

// ─── 匯出操作區（ADR-021：原頂層「匯出」tab 收進案件詳情）────────────────────
// 沿用原 ExportPanel（features/export/Export.tsx，功能收編完成後已刪除）的模式：
// 檔案下載走 window.open（vite proxy / gateway 注入身分），
// wi-preview 走 apiGet 顯示摘要。worksheet id 直接用案件的 worksheet_id，不依賴全域 activeWs。

interface DetailPanelProps {
  item: CaseOut
  /** 目前檢視的版本（預設＝代表版，可由左側展開列指定歷史版） */
  view: CaseVersionBrief
  onOpenWorkbench: (item: CaseOut, view: CaseVersionBrief) => void
  /** 唯讀身分（viewer）：寫入入口停用並說明，只留「檢視」 */
  readOnly?: boolean
}

/**
 * 工時表詳情（清單右側）：只顯示版本資訊與「編輯工時表」（ADR-039 U4）。
 * 可用性仍沿用既有 status 規則（歷史版通常非 draft/approved 代表版狀態，自然不可操作），
 * 不自創權限。
 */
function DetailPanel({ item, view, onOpenWorkbench, readOnly }: DetailPanelProps) {
  const { t, i18n } = useTranslation()

  const isLatest = view.process_version_id === item.process_version_id
  // 守則 §1「案件＝單一當前狀態」：狀態流轉只允許在**代表版（最新版）**上進行。
  // 否則核准一個歷史 draft 會讓同一條版本鏈出現兩個 approved（案件當前狀態不再唯一）。

  return (
    <div className="flex flex-col h-full overflow-y-auto p-4 space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-start gap-2">
        <h2 className="text-lg font-semibold text-slate-800 flex-1">
          {item.process_name}
          {item.model_label && <span className="ml-1 text-base font-normal text-slate-500">· {item.model_label}</span>}
        </h2>
        <StatusBadge status={view.status} />
      </div>

      {/* 目前檢視版本（C-1：詳情頂部標示是哪一版） */}
      <div
        className={`flex flex-wrap items-center gap-2 text-sm rounded-lg px-3 py-2 ${
          isLatest ? 'bg-sky-50 text-sky-800' : 'bg-amber-50 text-amber-800'
        }`}
        data-testid="viewing-version"
      >
        <span className="font-semibold">{view.version_no}</span>
        <span>· {isLatest ? t('cases.detail.latest') : t('cases.detail.history')}</span>
        <span className="text-xs opacity-75">{t('cases.detail.versionTotal', { count: item.version_count })}</span>
        {!isLatest && (
          <span className="text-xs">{t('cases.detail.historyReadonly')}</span>
        )}
      </div>

      {/* Info grid */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm bg-slate-50 rounded-lg p-3">
        <span className="text-slate-500">{t('cases.detail.site')}</span>
        <span className="font-medium">{item.site_name}</span>
        <span className="text-slate-500">{t('cases.detail.product')}</span>
        <span className="font-medium">{item.product_name}</span>
        <span className="text-slate-500">{t('cases.detail.sku')}</span>
        <span className="font-medium">{item.sku_name}</span>
        <span className="text-slate-500">{t('cases.detail.version')}</span>
        <span className="font-medium">{view.version_no}</span>
        <span className="text-slate-500">{t('cases.detail.totalTmu')}</span>
        <span className="font-medium text-emerald-600">
          {view.total_tmu != null ? `${view.total_tmu} TMU` : '—'}
        </span>
        <span className="text-slate-500">{t('cases.detail.createdAt')}</span>
        <span className="font-medium">{new Date(view.created_at).toLocaleString(i18n.language)}</span>
        {view.approved_at && (
          <>
            <span className="text-slate-500">{t('cases.detail.approvedAt')}</span>
            <span className="font-medium">{new Date(view.approved_at).toLocaleString(i18n.language)}</span>
          </>
        )}
      </div>

      {/* Action buttons */}
      <div className="flex flex-wrap gap-2">
        {/* 歷史版唯讀：直接停用入口，而非讓使用者編輯到存檔才撞後端 NotEditable */}
        <button
          disabled={!isLatest || readOnly}
          data-testid="detail-edit"
          onClick={() => onOpenWorkbench(item, view)}
          title={readOnly ? t('cases.page.viewerTip') : isLatest ? undefined : t('cases.detail.historyReadonlyTip')}
          className="px-3 py-1.5 bg-violet-600 text-white rounded text-sm disabled:opacity-40 disabled:cursor-not-allowed hover:bg-violet-700 transition-colors"
        >
          {t('cases.detail.editWorksheet')}
        </button>
        {readOnly && (
          <button onClick={() => onOpenWorkbench(item, view)} data-testid="detail-view"
            className="px-3 py-1.5 border rounded text-sm hover:bg-slate-50 transition-colors">
            {t('cases.detail.viewWorksheet')}
          </button>
        )}
        {readOnly && <span className="self-center text-xs text-slate-500">{t('cases.page.viewerTip')}</span>}
        {!readOnly && !isLatest && (
          <span className="self-center text-xs text-slate-500">{t('cases.detail.historyReadonlyTip')}</span>
        )}
      </div>
      {/* ADR-039 U4：核准、退役、匯出、簽核歷程都在工時表頁步驟 4 */}
      <p className="text-xs text-slate-500" data-testid="detail-step4-hint">{t('cases.detail.step4Hint')}</p>
    </div>
  )
}

// ─── Main page ────────────────────────────────────────────────────────────────

export function CasesPage() {
  const { t } = useTranslation()
  const { data: me } = useMe()
  const [statusFilter, setStatusFilter] = useState<CaseStatus>('')
  // 案件識別＝代表版 worksheet_id；檢視版本另存（預設代表版）
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [viewVersionId, setViewVersionId] = useState<string | null>(null)
  const [expandedIds, setExpandedIds] = useState<string[]>([])
  const [showNewCase, setShowNewCase] = useState(false)
  const [productFilter, setProductFilter] = useState('')
  const [mineOnly, setMineOnly] = useState(false)
  const activeWs = useWorkspace((s) => s.activeWs)
  const setActiveCase = useWorkspace((s) => s.setActiveCase)
  const selectedActiveWs = useRef<string | null>(null)

  const { data, isLoading, error } = useCases({ status: statusFilter, mine: mineOnly })

  const products = useMemo(() => {
    const seen = new Map<string, string>()
    for (const i of data?.items ?? []) seen.set(i.product_id, i.product_name)
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]))
  }, [data])
  // 切換狀態分頁後產品可能不在清單裡：視同「全部產品」，不讓清單卡在空白。
  // 只篩已載入的資料（API 預設上限 100 筆，畫面沒有分頁）。
  const activeProduct = products.some(([id]) => id === productFilter) ? productFilter : ''
  const items = (data?.items ?? []).filter((i) => !activeProduct || i.product_id === activeProduct)

  const selectedItem = data?.items.find((i) => i.worksheet_id === selectedId) ?? null
  // 目前檢視版本：展開列指定者，否則代表版
  const viewedVersion = selectedItem
    ? selectedItem.versions.find((v) => v.process_version_id === viewVersionId)
      ?? repVersionOf(selectedItem)
    : null

  useEffect(() => {
    if (!data || !activeWs || selectedActiveWs.current === activeWs) return
    const item = data.items.find((candidate) =>
      candidate.versions.some((version) => version.worksheet_id === activeWs),
    )
    if (!item) return
    const version = item.versions.find((candidate) => candidate.worksheet_id === activeWs)
    setSelectedId(item.worksheet_id)
    setViewVersionId(version?.process_version_id ?? item.process_version_id)
    selectedActiveWs.current = activeWs
  }, [activeWs, data])

  const selectCase = (item: CaseOut) => {
    setSelectedId(item.worksheet_id)
    setViewVersionId(item.process_version_id)
  }
  const selectVersion = (item: CaseOut, v: CaseVersionBrief) => {
    setSelectedId(item.worksheet_id)
    setViewVersionId(v.process_version_id)
  }
  const toggleExpand = (id: string) =>
    setExpandedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))

  // 「編輯工時表」（ADR-021 Phase 3）：寫入 activeWs＋案件情境 meta（WorksheetPage 狀態列用），
  // 再切到 wi tab（WiWorkbench 工時表編輯器）。custom event 讓 App.tsx 切 tab，免 prop drilling。
  // C-1：帶**目前檢視版本**的 worksheet_id，不固定用代表版。
  const handleOpenWorkbench = (item: CaseOut, view: CaseVersionBrief) => openWorksheet(item, view)

  // 「新建案件」（ADR-021 Phase 3，取代已刪除的全域 WorksheetBar ＋新建工序表流程）：
  // 建立成功、或從引導區塊選「繼續編輯現有草稿」，都直接進入該工序表的編輯情境
  const handleOpenWorksheet = (worksheetId: string, meta: ActiveCaseMeta) => {
    setShowNewCase(false)
    setActiveCase(worksheetId, meta)
    window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'wi' }))
  }

  return (
    <div className="bg-white rounded-xl border flex h-full overflow-hidden" style={{ minHeight: 0 }}>
      {showNewCase && <NewCaseModal onClose={() => setShowNewCase(false)} onOpenWorksheet={handleOpenWorksheet} />}
      {/* ── Left list panel ── */}
      <div
        className="flex flex-col flex-shrink-0 border-r"
        style={{ flexBasis: '360px', minWidth: 0 }}
      >
        {/* 新建案件（analyst+）：選產品/SKU → 建工序表 → 進入編輯情境 */}
        <div className="border-b px-3 py-2 bg-slate-50">
          <button
            onClick={() => setShowNewCase(true)}
            disabled={!canEdit(me)}
            title={canEdit(me) ? undefined : t('cases.page.viewerTip')}
            data-testid="case-new"
            className="w-full disabled:opacity-40 disabled:cursor-not-allowed px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 transition-colors"
          >
            {t('cases.list.newCase')}
          </button>
        </div>
        {/* Status filter tabs */}
        <div className="flex border-b bg-slate-50">
          {STATUS_TABS.map((tab) => (
            <button
              key={tab.value}
              onClick={() => { setStatusFilter(tab.value); setSelectedId(null); setViewVersionId(null) }}
              className={`flex-1 py-2 text-xs font-medium transition-colors ${
                statusFilter === tab.value
                  ? 'bg-white text-sky-600 border-b-2 border-sky-500'
                  : 'text-slate-500 hover:text-slate-700'
              }`}
            >
              {t(tab.labelKey)}
            </button>
          ))}
        </div>

        {/* 產品篩選（ADR-039 D3；在已載入的清單上篩）＋只看我的（後端篩） */}
        <div className="border-b px-3 py-1.5 bg-slate-50 flex items-center gap-2 text-xs">
          <label className="flex items-center gap-1 text-slate-600 shrink-0">
            <input type="checkbox" checked={mineOnly} data-testid="case-mine-filter"
              onChange={(e) => { setMineOnly(e.target.checked); setSelectedId(null); setViewVersionId(null) }} />
            {t('cases.list.mineOnly')}
          </label>
        {products.length > 1 && (
          <>
            <label htmlFor="case-product-filter" className="text-slate-500">{t('cases.list.productFilter')}</label>
            <select id="case-product-filter" data-testid="case-product-filter" value={activeProduct}
              onChange={(e) => { setProductFilter(e.target.value); setSelectedId(null); setViewVersionId(null) }}
              className="flex-1 border rounded px-1 py-0.5">
              <option value="">{t('cases.list.allProducts')}</option>
              {products.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select>
          </>
        )}
        </div>

        {/* List content */}
        <div className="flex-1 overflow-y-auto">
          {isLoading && (
            <p className="p-4 text-sm text-slate-400">{t('cases.list.loading')}</p>
          )}
          {error && (
            <p className="p-4 text-sm text-red-600">{t('cases.list.loadFailed', { message: (error as Error).message })}</p>
          )}
          {!isLoading && !error && items.length === 0 && (
            <p className="p-4 text-sm text-slate-400">{t('cases.list.empty')}</p>
          )}
          {items.map((item) => (
            <CaseItem
              key={item.worksheet_id}
              item={item}
              selected={selectedId === item.worksheet_id}
              expanded={expandedIds.includes(item.worksheet_id)}
              viewingVersionId={selectedId === item.worksheet_id ? viewVersionId : null}
              onSelect={() => selectCase(item)}
              onToggleExpand={() => toggleExpand(item.worksheet_id)}
              onSelectVersion={(v) => selectVersion(item, v)}
              showOwner={canPublish(me)}
              onOpenTodo={() => openWorksheet(item, undefined, 4)}
            />
          ))}
        </div>

        {/* Footer count（P1-A：total 語意＝案件數，非版本數） */}
        {data != null && (
          <div className="border-t px-3 py-1.5 text-xs text-slate-400">
            {t('cases.list.total', { count: data.total })}
          </div>
        )}
      </div>

      {/* ── Right detail panel ── */}
      <div className="flex-1 overflow-hidden" style={{ minWidth: 0 }}>
        {selectedItem && viewedVersion ? (
          <DetailPanel item={selectedItem} view={viewedVersion} onOpenWorkbench={handleOpenWorkbench} readOnly={!canEdit(me)} />
        ) : (
          <div className="h-full flex items-center justify-center text-slate-400 text-sm">
            {t('cases.list.selectHint')}
          </div>
        )}
      </div>
    </div>
  )
}
