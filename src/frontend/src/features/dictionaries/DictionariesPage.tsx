/**
 * DictionariesPage — H-01/02 主數據管理
 *
 * 為什麼不叫「字典」：在 v2，「字典」只指 MOST 規則值（rule_sets ＋ 12 張子表，
 * 有版本、clone-on-write、須可回放），那是 features/dictionary/ 的「MOST 字典」頁。
 * 本頁是主數據——詞彙庫與範本庫是廠內現況（可從 MES/ERP/PLM 同步），無版本、跟隨現實，
 * 不影響工時計算結果。見 ADR-024。
 *
 * Tab 1「詞彙庫」: WorkVocabItem（無刪除，只能停用）(viewer 唯讀；analyst+ 可新增/停用/啟用)
 * Tab 2「動作模組範本」: MotionTemplate list + promote (approver+ 才顯示升格按鈕)
 * Tab 3「英文覆核」: ADR-032 D6 待審清單 ＋ 逐條覆核／指派（本頁已由側欄
 *   minRole:'analyst' gating，見 features/layout/Sidebar.tsx——與 D6「誰看得到：
 *   analyst 以上」一致；**寫入入口另由 I18nReviewTab 自己用 canEdit(me) 再擋一層**，
 *   兩層擋的是不同的事：側欄擋「進得來嗎」、頁內擋「看得到寫入嗎」）
 */
import { useState, useRef, useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { useMe, canEdit, canPublish } from '../../shared/auth/useMe'
import {
  useVocabItems,
  fetchVocab,
  vocabQueryKey,
  useCreateVocabItem,
  usePatchVocabItem,
  useMotionTemplates,
  usePromoteTemplate,
  type VocabFilters,
  type TemplateFilters,
} from './api'
import { I18nReviewTab } from './I18nReviewTab'
import { VocabNameCell } from './VocabNameCell'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiPost } from '../../shared/api/client'
import { VOCAB_KINDS as SHARED_VOCAB_KINDS, type VocabKind } from '../../shared/vocab/kinds'
import type { VocabItem } from './api'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'

// ── constants ─────────────────────────────────────────────────────────────────

// ADR-043 D1：零件／工具／地點／手
const VOCAB_KINDS = SHARED_VOCAB_KINDS

/** 未知 kind 原樣顯示（後端新增列舉值時不會變成空白）。 */
const kindLabel = (t: TFunction, kind: string) =>
  (VOCAB_KINDS as readonly string[]).includes(kind) ? t(`masterData.vocabKind.${kind}`) : kind

/** 後端比對同名用的正規化（去頭尾空白、合併空白、不分大小寫）。 */
const norm = (s: string | null | undefined) => (s ?? '').normalize('NFKC').replace(/\s+/g, ' ').trim().toLowerCase()
/** 同名就是同一個東西的類別：零件、地點、工具一組；手自己一組（對齊後端 vocab_kinds.group_of）。 */
const kindGroup = (k: string) => (k === 'hand' ? 'hand' : 'obj')

/** 同類別組內中文名或英文名（正規化後）相同的既有詞彙；沒有回 undefined。 */
function findDuplicate(all: VocabItem[], name: string, kind: string): VocabItem | undefined {
  const n = norm(name)
  if (!n) return undefined
  return all.find(v => kindGroup(v.kind) === kindGroup(kind) && (norm(v.name_zh) === n || norm(v.name_en) === n))
}

// ── simple debounce hook ──────────────────────────────────────────────────────

/** 值停下來 delay 毫秒後才更新（輸入中不打 API）。 */
function useDebounced<T>(value: T, delay = 300): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setV(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return v
}

function useDebouncedState(delay = 300): [string, string, (v: string) => void] {
  const [raw, setRaw] = useState('')
  const [debounced, setDebounced] = useState('')
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const set = (v: string) => {
    setRaw(v)
    if (timer.current != null) clearTimeout(timer.current)
    timer.current = setTimeout(() => setDebounced(v), delay)
  }
  return [raw, debounced, set]
}

// ── Tab 1 ─────────────────────────────────────────────────────────────────────

function VocabTab() {
  const { t, i18n } = useTranslation()
  const { data: me } = useMe()
  const canModify = canEdit(me)

  const [kindFilter, setKindFilter] = useState<string>('')
  const [rawQ, debouncedQ, setQ] = useDebouncedState(300)

  const filters: VocabFilters = { limit: 100, include_inactive: true }
  if (kindFilter) filters.kind = kindFilter
  if (debouncedQ) filters.q = debouncedQ

  const { data: items = [], isLoading, error } = useVocabItems(filters)
  const create = useCreateVocabItem()
  const patch = usePatchVocabItem()
  const [okMsg, setOkMsg] = useState<string | null>(null)
  const [hlId, setHlId] = useState<string | null>(null)
  const hlTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => () => { if (hlTimer.current != null) clearTimeout(hlTimer.current) }, [])
  const flash = (msg: string, id?: string) => {
    setOkMsg(msg)
    if (id) {
      setHlId(id)
      if (hlTimer.current != null) clearTimeout(hlTimer.current)
      hlTimer.current = setTimeout(() => setHlId(null), 2500)
    }
  }

  const [showForm, setShowForm] = useState(false)
  const [newName, setNewName] = useState('')
  const [newKind, setNewKind] = useState<VocabKind>('part')
  const canChangeKind = canPublish(me)  // 正式詞彙的類別跨 SKU 共用：approver 以上（ADR-043 D1）
  const [kindMsg, setKindMsg] = useState<string | null>(null)
  const handleKind = async (item: { id: string; kind: string; name_zh?: string }, kind: string) => {
    setKindMsg(null)
    // 改到或改離工具：已核准版本用到的話，後端另建新物件（類別不影響 LB 匯出，ADR-044）
    if ((item.kind === 'tool') !== (kind === 'tool') && !window.confirm(t('masterData.vocab.kindToolWarning'))) return
    try {
      await patch.mutateAsync({ id: item.id, body: { kind: kind as VocabKind } })
      flash(t('masterData.vocab.updated', { name: item.name_zh ?? '' }), item.id)
    } catch (e) {
      const det = e instanceof ApiError ? ((e.detail as { detail?: { code?: string; count?: number } } | null)?.detail ?? null) : null
      if (det?.code !== 'VOCAB_KIND_ZONES_CONFLICT') { setKindMsg(resolveErrorMessage(e, i18n)); return }
      if (!window.confirm(t('workbench.substep.kindClearsZones', { count: det.count ?? 1 }))) return
      try {
        await patch.mutateAsync({ id: item.id, body: { kind: kind as VocabKind, clear_conflicting_zones: true } })
        flash(t('masterData.vocab.updated', { name: item.name_zh ?? '' }), item.id)
      } catch (e2) { setKindMsg(resolveErrorMessage(e2, i18n)) }
    }
  }
  const [formMsg, setFormMsg] = useState('')

  // 重複檢查：用後端的 q 節選查同名（停止輸入 300ms 後才查），不拉整份清單；比對（正規化、同類別組）在前端做。
  // 查到結果前不能按建立；送出時再查一次最新的（別人剛建的也擋得到）。
  const trimmedName = newName.trim()
  const debouncedName = useDebounced(trimmedName, 300)
  const dupFilters: VocabFilters = { q: trimmedName, limit: 500, include_inactive: true }
  const dupQuery = useVocabItems({ ...dupFilters, q: debouncedName }, { enabled: showForm && !!debouncedName })
  const dupSettled = debouncedName === trimmedName && !dupQuery.isFetching
  const dup = showForm && debouncedName === trimmedName ? findDuplicate(dupQuery.data ?? [], newName, newKind) : undefined
  const [forceNew, setForceNew] = useState(false)
  const qcDup = useQueryClient()

  const handleCreate = async () => {
    if (!trimmedName) return
    if (!forceNew) {
      try {
        const fresh = await qcDup.fetchQuery({
          queryKey: vocabQueryKey(dupFilters), queryFn: () => fetchVocab(dupFilters), staleTime: 0,
        })
        if (findDuplicate(fresh, trimmedName, newKind)) return  // 提示由上面的 dup 顯示（同一個查詢鍵）
      } catch (e) { setFormMsg(resolveErrorMessage(e, i18n)); return }
    }
    const name = trimmedName
    create.mutate(
      { kind: newKind, name_zh: name },
      {
        onSuccess: (r) => {
          setNewName(''); setShowForm(false); setFormMsg(''); setForceNew(false)
          flash(t('masterData.vocab.created', { name }), r?.id)
        },
        onError: (e) => setFormMsg(t('masterData.vocab.createFailed', { message: (e as Error).message })),
      },
    )
  }

  const handleToggleActive = (id: string, name: string, current: boolean) => {
    patch.mutate({ id, body: { is_active: !current } }, {
      onSuccess: () => flash(t(current ? 'masterData.vocab.deactivated' : 'masterData.vocab.activated', { name }), id),
    })
  }

  // 已停用的排在清單底部（同組內維持後端的類別、名稱順序）
  const sorted = [...items].sort((a, b) => Number(!a.is_active) - Number(!b.is_active))

  // 補翻譯正式詞彙的名稱（一次最多 40 個，後端回 remaining）；翻不出來的按「修改名稱」自己填
  const qc = useQueryClient()
  const missingCount = items.filter(i => i.is_active && i.name_en_state === 'missing').length
  const [trNote, setTrNote] = useState<string | null>(null)
  const translate = useMutation({
    mutationFn: () => apiPost<{ translated: unknown[]; skipped: unknown[]; remaining: number; ai_error: string | null }>(
      '/api/v2/vocab/translate-names', {}),
    onSuccess: (r) => {
      const parts: string[] = []
      if (r.ai_error) parts.push(t(`cases.candidates.aiError.${['disabled', 'unreachable', 'timeout', 'quota_exceeded', 'circuit_open'].includes(r.ai_error) ? r.ai_error : 'other'}`))
      if (r.translated.length) parts.push(t('cases.candidates.translateDone', { count: r.translated.length }))
      if (r.skipped.length) parts.push(t('cases.candidates.translateSkipped', { count: r.skipped.length }))
      if (r.remaining) parts.push(t('cases.candidates.translateMore', { count: r.remaining }))
      setTrNote(parts.join(' ') || t('cases.candidates.translateNone'))
      qc.invalidateQueries({ queryKey: ['vocab-items'] })
    },
    onError: (e) => setTrNote(resolveErrorMessage(e, i18n)),
  })

  if (isLoading) return <div className="p-4 text-slate-500 text-sm">{t('masterData.vocab.loading')}</div>
  if (error) return <div className="p-4 text-red-600 text-sm">{t('masterData.loadError', { message: (error as Error).message })}</div>

  return (
    <div className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2">
        <input
          className="border rounded px-2 py-1 text-sm w-44"
          placeholder={t('masterData.vocab.searchPlaceholder')}
          value={rawQ}
          onChange={e => setQ(e.target.value)}
        />
        <select
          className="border rounded px-2 py-1 text-sm"
          value={kindFilter}
          onChange={e => setKindFilter(e.target.value)}
        >
          <option value="">{t('masterData.vocab.allKinds')}</option>
          {VOCAB_KINDS.map(k => (
            <option key={k} value={k}>{kindLabel(t, k)}</option>
          ))}
        </select>
        {canModify && missingCount > 0 && (
          <button type="button" className="px-2 py-1 border rounded text-sm disabled:opacity-40" data-testid="vocab-translate"
            title={t('vocabName.translateHint')} disabled={translate.isPending} onClick={() => translate.mutate()}>
            {translate.isPending ? t('cases.candidates.translating') : t('vocabName.translateActive', { count: missingCount })}
          </button>
        )}
        {canModify && (
          <button
            className="ml-auto px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 disabled:opacity-40"
            onClick={() => setShowForm(v => !v)}
          >
            {showForm ? t('masterData.vocab.cancel') : t('masterData.vocab.add')}
          </button>
        )}
      </div>

      {/* Inline create form */}
      {showForm && canModify && (
        <div className="border rounded p-3 bg-slate-50 flex flex-wrap gap-2 items-end text-sm">
          <label className="flex flex-col gap-0.5">
            {t('masterData.vocab.nameLabel')}
            <input
              className="border rounded px-2 py-1 w-44"
              value={newName}
              onChange={e => { setNewName(e.target.value); setForceNew(false) }}
              placeholder={t('masterData.vocab.namePlaceholder')}
            />
          </label>
          <label className="flex flex-col gap-0.5">
            {t('masterData.vocab.kindLabel')}
            <select
              className="border rounded px-2 py-1"
              value={newKind}
              onChange={e => { setNewKind(e.target.value as VocabKind); setForceNew(false) }}
            >
              {VOCAB_KINDS.map(k => <option key={k} value={k}>{kindLabel(t, k)}</option>)}
            </select>
          </label>
          <button
            className="px-3 py-1 bg-blue-600 text-white rounded disabled:opacity-40"
            disabled={!newName.trim() || create.isPending || (!!dup && !forceNew) || (!forceNew && !dupSettled)}
            title={!newName.trim() ? t('masterData.vocab.needName') : undefined}
            onClick={handleCreate}
          >
            {create.isPending ? t('masterData.vocab.creating') : t('masterData.vocab.create')}
          </button>
          {!newName.trim() && <span className="text-xs text-slate-500" data-testid="vocab-need-name">{t('masterData.vocab.needName')}</span>}
          {dup && !forceNew && (
            <span className="flex flex-wrap items-center gap-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-800" role="alert" data-testid="vocab-dup">
              {t('masterData.vocab.dupTitle', { name: dup.name_zh, kind: kindLabel(t, dup.kind) })}
              <button type="button" className="underline" data-testid="vocab-dup-use"
                onClick={() => { setShowForm(false); setNewName(''); setQ(dup.name_zh); setKindFilter('') }}>{t('masterData.vocab.dupUse')}</button>
              <button type="button" className="underline" data-testid="vocab-dup-force" onClick={() => setForceNew(true)}>{t('masterData.vocab.dupForce')}</button>
            </span>
          )}
          {formMsg && <span className="text-red-600">{formMsg}</span>}
        </div>
      )}

      {okMsg && <p className="text-xs text-emerald-700" role="status" data-testid="vocab-ok-msg">{okMsg}</p>}
      <p className="text-xs text-slate-500" data-testid="vocab-no-delete">{t('masterData.vocab.noDeleteNote')}</p>
      {trNote && <p className="text-xs text-slate-600" role="status" data-testid="vocab-translate-note">{trNote}</p>}
      {kindMsg && <p className="text-xs text-red-700" role="alert" data-testid="vocab-kind-msg">{kindMsg}</p>}

      {/* Table */}
      <div className="bg-white rounded-xl border overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-slate-100 text-left text-xs uppercase tracking-wide text-slate-500">
              <th className="px-3 py-2">{t('vocabName.zhLabel')} / {t('vocabName.enLabel')}</th>
              <th className="px-3 py-2">{t('masterData.vocab.colKind')}</th>
              <th className="px-3 py-2">{t('masterData.vocab.colSource')}</th>
              <th className="px-3 py-2">{t('masterData.vocab.colStatus')}</th>
              {canModify && <th className="px-3 py-2">{t('masterData.vocab.colActions')}</th>}
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td colSpan={canModify ? 5 : 4} className="px-3 py-6 text-center text-slate-400">
                  {t('masterData.vocab.empty')}
                </td>
              </tr>
            )}
            {sorted.map(item => (
              <tr key={item.id} data-testid={`vocab-row-${item.id}`} className={`border-t transition-colors ${item.is_active ? '' : 'opacity-50'} ${hlId === item.id ? 'bg-yellow-100' : ''}`}>
                <td className="px-3 py-2 font-medium"><VocabNameCell item={item} editable={canModify} onSaved={name => flash(t('masterData.vocab.updated', { name }), item.id)} /></td>
                <td className="px-3 py-2">
                  {canChangeKind && item.kind !== 'hand'
                    ? <select className="text-xs border rounded px-1" value={item.kind} disabled={patch.isPending}
                        data-testid={`vocab-kind-${item.id}`} aria-label={t('masterData.vocab.kindLabel')}
                        onChange={e => void handleKind(item, e.target.value)}>
                        {(['part', 'tool', 'place'] as const).map(k => <option key={k} value={k}>{kindLabel(t, k)}</option>)}
                      </select>
                    : <span className="px-1.5 py-0.5 rounded text-xs bg-slate-100 text-slate-700">
                        {kindLabel(t, item.kind)}
                      </span>}
                </td>
                <td className="px-3 py-2 text-slate-500">{item.source_system}</td>
                <td className="px-3 py-2">
                  <span className={`px-1.5 py-0.5 rounded text-xs font-medium ${item.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200 text-slate-600'}`}>
                    {item.is_active ? t('masterData.active') : t('masterData.inactive')}
                  </span>
                </td>
                {canModify && (
                  <td className="px-3 py-2">
                    <button
                      className={`px-2 py-0.5 rounded text-xs disabled:opacity-40 ${item.is_active ? 'bg-amber-100 text-amber-800 hover:bg-amber-200' : 'bg-emerald-100 text-emerald-800 hover:bg-emerald-200'}`}
                      disabled={patch.isPending}
                      onClick={() => handleToggleActive(item.id, item.name_zh, item.is_active)}
                    >
                      {item.is_active ? t('masterData.inactive') : t('masterData.active')}
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ── Tab 2 ─────────────────────────────────────────────────────────────────────

function TemplatesTab() {
  const { t } = useTranslation()
  const { data: me } = useMe()
  const canPromote = canPublish(me)

  const [rawQ, debouncedQ, setQ] = useDebouncedState(300)
  const [statusFilter, setStatusFilter] = useState<string>('')

  const filters: TemplateFilters = {}
  if (statusFilter) filters.status = statusFilter
  if (debouncedQ) filters.q = debouncedQ

  const { data: templates = [], isLoading, error } = useMotionTemplates(filters)
  const promote = usePromoteTemplate()

  const [promoteMsg, setPromoteMsg] = useState<Record<string, string>>({})

  const handlePromote = (id: string) => {
    promote.mutate(id, {
      onSuccess: () => setPromoteMsg(prev => ({ ...prev, [id]: '' })),
      onError: (e) => setPromoteMsg(prev => ({ ...prev, [id]: (e as Error).message })),
    })
  }

  if (isLoading) return <div className="p-4 text-slate-500 text-sm">{t('masterData.templates.loading')}</div>
  if (error) return <div className="p-4 text-red-600 text-sm">{t('masterData.loadError', { message: (error as Error).message })}</div>

  return (
    <div className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2">
        <input
          className="border rounded px-2 py-1 text-sm w-44"
          placeholder={t('masterData.templates.searchPlaceholder')}
          value={rawQ}
          onChange={e => setQ(e.target.value)}
        />
        <select
          className="border rounded px-2 py-1 text-sm"
          value={statusFilter}
          onChange={e => setStatusFilter(e.target.value)}
        >
          <option value="">{t('masterData.templates.allStatuses')}</option>
          <option value="draft">{t('masterData.templates.statusDraft')}</option>
          <option value="standard">{t('masterData.templates.statusStandard')}</option>
        </select>
      </div>

      {/* Table */}
      <div className="bg-white rounded-xl border overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-slate-100 text-left text-xs uppercase tracking-wide text-slate-500">
              <th className="px-3 py-2">{t('masterData.templates.colName')}</th>
              <th className="px-3 py-2">{t('masterData.templates.colSeq')}</th>
              <th className="px-3 py-2">{t('masterData.templates.colStatus')}</th>
              <th className="px-3 py-2">{t('masterData.templates.colOwner')}</th>
              {canPromote && <th className="px-3 py-2">{t('masterData.templates.colActions')}</th>}
            </tr>
          </thead>
          <tbody>
            {templates.length === 0 && (
              <tr>
                <td colSpan={canPromote ? 5 : 4} className="px-3 py-6 text-center text-slate-400">
                  {t('masterData.templates.empty')}
                </td>
              </tr>
            )}
            {templates.map(tpl => (
              <tr key={tpl.id} className="border-t">
                <td className="px-3 py-2 font-medium">{tpl.name_zh}</td>
                <td className="px-3 py-2">
                  <span className="px-1.5 py-0.5 rounded text-xs bg-blue-100 text-blue-800">{tpl.seq_kind}</span>
                </td>
                <td className="px-3 py-2">
                  <span className={`px-1.5 py-0.5 rounded text-xs font-medium ${tpl.status === 'standard' ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                    {tpl.status === 'standard' ? t('masterData.templates.plantStandard') : t('masterData.templates.draft')}
                  </span>
                </td>
                <td className="px-3 py-2 text-slate-500">{tpl.owner ?? '—'}</td>
                {canPromote && (
                  <td className="px-3 py-2">
                    {tpl.status === 'draft' ? (
                      <div className="flex items-center gap-1">
                        <button
                          className="px-2 py-0.5 rounded text-xs bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-40"
                          disabled={promote.isPending}
                          onClick={() => handlePromote(tpl.id)}
                        >
                          {t('masterData.templates.promote')}
                        </button>
                        {promoteMsg[tpl.id] && (
                          <span className="text-xs text-red-600">{promoteMsg[tpl.id]}</span>
                        )}
                      </div>
                    ) : (
                      <span className="text-xs text-slate-400">{t('masterData.templates.alreadyStandard')}</span>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ── DictionariesPage ──────────────────────────────────────────────────────────

type DictTab = 'vocab' | 'templates' | 'i18n-review'

export function DictionariesPage() {
  const { t } = useTranslation()
  const { data: me } = useMe()
  const [activeTab, setActiveTab] = useState<DictTab>('vocab')

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-xl border p-4">
        <h2 className="font-semibold">{t('masterData.heading')}</h2>
        <p className="text-xs text-slate-500 mt-0.5">
          {t('masterData.description', {
            employee: me?.employee_no ?? '',
            roles: me?.roles?.join(' · ') || 'viewer',
          })}
        </p>
      </div>

      {/* Tab bar（三個標籤都走 i18n key：ADR-032 Phase A 第 2 批已補上前兩個） */}
      <div className="flex border-b bg-white rounded-t-xl overflow-hidden">
        {([
          ['vocab', t('masterData.tab.vocab')],
          ['templates', t('masterData.tab.templates')],
          ['i18n-review', t('i18nReview.tabLabel')],
        ] as [DictTab, string][]).map(([id, label]) => (
          <button
            key={id}
            onClick={() => setActiveTab(id)}
            className={`px-5 py-2.5 text-sm font-medium border-b-2 transition-colors ${
              activeTab === id
                ? 'border-blue-600 text-blue-700'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div>
        {activeTab === 'vocab' && <VocabTab />}
        {activeTab === 'templates' && <TemplatesTab />}
        {activeTab === 'i18n-review' && <I18nReviewTab />}
      </div>
    </div>
  )
}
