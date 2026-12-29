// 新增工時表（ADR-039 D4）：選產品 → SKU → 線別，沒有的就地新增；依「這個 SKU＋線別」已有的版本決定動作。
//
// - 沒有版本 → 建立。
// - 最新版是草稿 → 只給「繼續編輯」（不另開空白版，免得同一線別疊出多個草稿）。
// - 最新版已核准／退役 → 預設「從最新版複製開新版本」（POST /worksheets/{id}/clone，列、cycle、level、距離檢查開關
//   一起複製），另可開空白新版本；若還有較舊的草稿，另列「繼續編輯（較舊草稿）」。
//
// 守則（沿用 P1-C）：產品、SKU 不自動預選（舊行為會默默在同一 SKU 上多一版）。
// 版號由後端以 SKU 範圍的版本數＋1 產生，所以按鈕上的版號用 `wss.length + 1`，不假造 v1。
// 線別空白＝預設線別；後端 model_label 為 NULL 與空字串視為同一個線別（cases_service 以 coalesce 聚合）。
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import {
  useProducts, useSkus, useSites, useWorksheetsBySku, useCreateWorksheet, useCreateProduct, useCreateSku,
  useCloneWorksheet, type WorksheetSummary,
} from '../catalog/api'
import { useMe } from '../../shared/auth/useMe'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import type { ActiveCaseMeta } from '../../shared/workspace'

interface NewCaseModalProps {
  onClose: () => void
  /** 打開某份工時表（新建、複製或繼續草稿） */
  onOpenWorksheet: (worksheetId: string, meta: ActiveCaseMeta) => void
}

const NEW = '__new__'
const norm = (v: string | null | undefined) => (v ?? '').trim()

export function NewCaseModal({ onClose, onOpenWorksheet }: NewCaseModalProps) {
  const { t, i18n } = useTranslation()
  const { data: me } = useMe()
  const qc = useQueryClient()
  const { data: products = [] } = useProducts()
  const { data: sites = [] } = useSites()
  const [pid, setPid] = useState('')
  const { data: skusFetched = [] } = useSkus(pid && pid !== NEW ? pid : undefined)
  // 剛建立的 SKU：清單重新讀回前先放進選項，下拉才選得中、「建立工時表」才點得到
  type SkuOption = (typeof skusFetched)[number]
  const [justCreated, setJustCreated] = useState<SkuOption | null>(null)
  const skus = justCreated && justCreated.product_id === pid && !skusFetched.some((s) => s.id === justCreated.id)
    ? [...skusFetched, justCreated] : skusFetched
  const [sid, setSid] = useState('')
  const skuReady = !!sid && sid !== NEW
  const { data: wss = [], isLoading: wssLoading } = useWorksheetsBySku(skuReady ? sid : undefined)
  const createWs = useCreateWorksheet()
  const cloneWs = useCloneWorksheet()
  const createProduct = useCreateProduct()
  const createSku = useCreateSku()

  const [line, setLine] = useState('')
  const [analyst, setAnalyst] = useState('')
  const [newProduct, setNewProduct] = useState({ name: '', site: '' })
  const [newSku, setNewSku] = useState({ code: '', name: '' })
  const [err, setErr] = useState<string | null>(null)
  // 另存新版：沿用上一版的工作站設置（預設）或從 DSX 預設工作站重新開始（ADR-047 D3）
  const [layoutMode, setLayoutMode] = useState<'carry' | 'fresh'>('carry')

  const product = products.find((p) => p.id === pid)
  const sku = skus.find((s) => s.id === sid)
  const skuLabel = sku ? (sku.name_zh ? `${sku.sku_code}（${sku.name_zh}）` : sku.sku_code) : ''
  const siteId = newProduct.site || (sites.length === 1 ? sites[0].id : '')

  const lineKey = norm(line)
  const existingLines = useMemo(() => [...new Set(wss.map((w) => norm(w.model_label)))], [wss])
  // 後端依建立時間由舊到新排序：最後一筆是最新版
  const sameLine = wss.filter((w) => norm(w.model_label) === lineKey)
  const latest = sameLine.at(-1)
  const latestIsDraft = latest?.status === 'draft'
  const olderDraft = latestIsDraft ? undefined : [...sameLine].reverse().find((w) => w.status === 'draft')
  const nextVersion = wss.length + 1
  // 換 SKU 或產線＝換了另存的來源，單選回到預設（不帶著上一個來源的選擇）
  useEffect(() => { setLayoutMode('carry') }, [sid, lineKey])
  const ready = skuReady && !wssLoading
  const busy = createWs.isPending || cloneWs.isPending
  const lineText = lineKey || t('cases.item.defaultLine')

  const meta = (versionNo: string, status: string): ActiveCaseMeta => ({
    processName: t('cases.item.line', { line: lineText }),
    productName: product?.name_zh ?? '',
    skuName: skuLabel,
    versionNo,
    status,
  })
  const fail = (e: unknown) => setErr(resolveErrorMessage(e, i18n))

  async function addProduct() {
    setErr(null)
    try {
      const p = await createProduct.mutateAsync({ site_id: siteId, name_zh: newProduct.name.trim() })
      setNewProduct({ name: '', site: '' })
      setPid(p.id)
      setSid('')
    } catch (e) { fail(e) }
  }
  async function addSku() {
    setErr(null)
    try {
      const s = await createSku.mutateAsync({
        product_id: pid, sku_code: newSku.code.trim(), name_zh: newSku.name.trim() || undefined,
      })
      setNewSku({ code: '', name: '' })
      setJustCreated({ id: s.id, product_id: pid, sku_code: s.sku_code, name_zh: s.name_zh, name_en: null, is_active: true })
      setSid(s.id)
    } catch (e) { fail(e) }
  }
  async function createBlank() {
    if (!skuReady) return
    setErr(null)
    try {
      const r = await createWs.mutateAsync({
        skuId: sid, body: { model_label: lineKey || undefined, analyst: analyst.trim() || undefined },
      })
      void qc.invalidateQueries({ queryKey: ['cases'] })
      onOpenWorksheet(r.worksheet_id, meta(r.version_no, r.status))
    } catch (e) { fail(e) }
  }
  async function cloneLatest(from: WorksheetSummary) {
    setErr(null)
    try {
      const r = await cloneWs.mutateAsync({ worksheetId: from.worksheet_id, skuId: sid, layoutMode: from.has_layout ? layoutMode : 'carry' })  // 沒有設置時看不到單選，不帶隱藏的 fresh
      void qc.invalidateQueries({ queryKey: ['cases'] })
      onOpenWorksheet(r.new_worksheet_id, meta(r.version_no, r.status))
    } catch (e) { fail(e) }
  }
  const continueDraft = (w: WorksheetSummary) => onOpenWorksheet(w.worksheet_id, meta(w.version_no, w.status))

  const selCls = 'border rounded px-2 py-1.5 text-sm bg-white w-full'
  const inCls = 'border rounded px-2 py-1 text-sm w-full'
  const primary = 'px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700 disabled:opacity-40'
  const secondary = 'px-3 py-1.5 border rounded text-sm hover:bg-slate-50 disabled:opacity-40'

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4" onClick={onClose}>
      <div
        className="bg-white rounded-xl shadow-xl w-full max-w-md p-5 space-y-3 max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-ws-title"
      >
        <h2 id="new-ws-title" className="font-semibold text-slate-800">{t('cases.newCase.title')}</h2>
        <p className="text-xs text-slate-500">{t('cases.newCase.subtitle')}</p>

        {/* 1. 產品 */}
        <label className="block text-sm">
          <span className="text-slate-600">{t('cases.newCase.product')}</span>
          <select className={selCls} value={pid} data-testid="new-ws-product"
            onChange={(e) => { setPid(e.target.value); setSid(''); setErr(null) }}>
            <option value="">{t('cases.newCase.selectProduct')}</option>
            {products.map((p) => (
              <option key={p.id} value={p.id}>{p.name_zh}{p.is_active ? '' : t('cases.newCase.inactiveSuffix')}</option>
            ))}
            <option value={NEW}>{t('cases.newCase.addProduct')}</option>
          </select>
        </label>
        {pid === NEW && (
          <div className="rounded border bg-slate-50 p-2 space-y-1.5" data-testid="new-product-form">
            <input className={inCls} maxLength={200} placeholder={t('cases.newCase.productNamePlaceholder')}
              value={newProduct.name} onChange={(e) => setNewProduct({ ...newProduct, name: e.target.value })}
              data-testid="new-product-name" />
            {sites.length === 0 && <p className="text-xs text-amber-700" data-testid="new-product-no-site">{t('cases.newCase.noSites')}</p>}
            {sites.length > 1 && (
              <select className={selCls} value={newProduct.site} data-testid="new-product-site"
                onChange={(e) => setNewProduct({ ...newProduct, site: e.target.value })}>
                <option value="">{t('cases.newCase.selectSite')}</option>
                {sites.map((s) => <option key={s.id} value={s.id}>{s.name_zh}</option>)}
              </select>
            )}
            <button type="button" className={secondary} data-testid="new-product-submit"
              disabled={!newProduct.name.trim() || !siteId || createProduct.isPending} onClick={addProduct}>
              {t('cases.newCase.createProduct')}
            </button>
          </div>
        )}

        {/* 2. SKU */}
        <label className="block text-sm">
          <span className="text-slate-600">{t('cases.newCase.sku')}</span>
          <select className={selCls} value={sid} disabled={!pid || pid === NEW} data-testid="new-ws-sku"
            onChange={(e) => { setSid(e.target.value); setErr(null) }}>
            <option value="">{!pid || pid === NEW ? t('cases.newCase.selectProductFirst') : t('cases.newCase.selectSku')}</option>
            {skus.map((s) => (
              <option key={s.id} value={s.id}>{s.sku_code}{s.name_zh ? `（${s.name_zh}）` : ''}</option>
            ))}
            {pid && pid !== NEW && <option value={NEW}>{t('cases.newCase.addSku')}</option>}
          </select>
        </label>
        {sid === NEW && (
          <div className="rounded border bg-slate-50 p-2 space-y-1.5" data-testid="new-sku-form">
            <input className={inCls} maxLength={100} placeholder={t('cases.newCase.skuCodePlaceholder')}
              value={newSku.code} onChange={(e) => setNewSku({ ...newSku, code: e.target.value })} data-testid="new-sku-code" />
            <input className={inCls} maxLength={200} placeholder={t('cases.newCase.skuNamePlaceholder')}
              value={newSku.name} onChange={(e) => setNewSku({ ...newSku, name: e.target.value })} data-testid="new-sku-name" />
            <button type="button" className={secondary} data-testid="new-sku-submit"
              disabled={!newSku.code.trim() || createSku.isPending} onClick={addSku}>
              {t('cases.newCase.createSku')}
            </button>
          </div>
        )}

        {/* 3. 線別 */}
        <label className="block text-sm">
          <span className="text-slate-600">{t('cases.newCase.line')}</span>
          <input className={inCls} maxLength={100} value={line} onChange={(e) => setLine(e.target.value)}
            placeholder={t('cases.newCase.linePlaceholder')} disabled={!skuReady} data-testid="new-ws-line" />
        </label>
        {ready && existingLines.length > 0 && (
          <div className="flex flex-wrap items-center gap-1 text-xs" data-testid="new-ws-existing-lines">
            <span className="text-slate-500">{t('cases.newCase.existingLines')}</span>
            {existingLines.map((l) => (
              <button key={l || '_'} type="button" onClick={() => setLine(l)} aria-pressed={l === lineKey}
                className={`px-1.5 py-0.5 rounded border ${l === lineKey ? 'bg-sky-600 text-white' : 'hover:bg-slate-50'}`}>
                {l || t('cases.item.defaultLine')}
              </button>
            ))}
          </div>
        )}

        {/* 4. 依這個 SKU＋線別的現況給動作 */}
        {ready && (
          <div className="rounded-lg border p-3 space-y-2 text-sm" data-testid="new-ws-plan">
            {!latest && <p className="text-slate-700">{t('cases.newCase.planNew', { line: lineText, n: nextVersion })}</p>}
            {latest && latestIsDraft && (
              <p className="text-slate-700">{t('cases.newCase.planDraft', { line: lineText, count: sameLine.length, v: latest.version_no })}</p>
            )}
            {latest && latestIsDraft && (
              <p className="text-xs text-slate-500" data-testid="new-ws-draft-hint">{t('cases.newCase.draftSaveAsHint')}</p>
            )}
            {latest && !latestIsDraft && (
              <p className="text-slate-700">{t('cases.newCase.planApproved', { line: lineText, v: latest.version_no })}</p>
            )}
            {latest && !latestIsDraft && (
              latest.has_layout ? (
                <fieldset className="space-y-1 text-sm" data-testid="new-ws-layout-mode">
                  <legend className="text-xs text-slate-500">{t('cases.newCase.layoutMode.legend')}</legend>
                  {(['carry', 'fresh'] as const).map((m) => (
                    <label key={m} className="flex items-start gap-2">
                      <input type="radio" name="new-ws-layout-mode" className="mt-1" checked={layoutMode === m}
                        onChange={() => setLayoutMode(m)} data-testid={`new-ws-layout-${m}`} />
                      <span>
                        <span className="text-slate-800">{t(`cases.newCase.layoutMode.${m}`)}</span>
                        <span className="block text-xs text-slate-500">{t(`cases.newCase.layoutMode.${m}Hint`)}</span>
                      </span>
                    </label>
                  ))}
                </fieldset>
              ) : (
                <p className="text-xs text-slate-500" data-testid="new-ws-layout-none">{t('cases.newCase.layoutMode.none')}</p>
              )
            )}
            <div className="flex flex-wrap gap-2">
              {!latest && (
                <button type="button" className={primary} disabled={busy} onClick={createBlank} data-testid="new-ws-create">
                  {t('cases.newCase.create', { n: nextVersion })}
                </button>
              )}
              {latest && latestIsDraft && (
                <button type="button" className={primary} disabled={busy} onClick={() => continueDraft(latest)} data-testid="new-ws-continue">
                  {t('cases.newCase.continueDraft', { v: latest.version_no })}
                </button>
              )}
              {latest && !latestIsDraft && (
                <>
                  <button type="button" className={primary} disabled={busy} onClick={() => cloneLatest(latest)} data-testid="new-ws-clone">
                    {t('cases.newCase.cloneLatest', { v: latest.version_no, n: nextVersion })}
                  </button>
                  <button type="button" className={secondary} disabled={busy} onClick={createBlank} data-testid="new-ws-blank">
                    {t('cases.newCase.blankVersion', { n: nextVersion })}
                  </button>
                  {olderDraft && (
                    <button type="button" className={secondary} disabled={busy} onClick={() => continueDraft(olderDraft)}
                      data-testid="new-ws-continue-older">
                      {t('cases.newCase.continueOlderDraft', { v: olderDraft.version_no })}
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        )}

        <details className="text-sm">
          <summary className="text-xs text-slate-500 cursor-pointer">{t('cases.newCase.more')}</summary>
          <label className="block mt-1">
            <span className="text-slate-600">{t('cases.newCase.analyst')}</span>
            <input className={inCls} maxLength={50} value={analyst} onChange={(e) => setAnalyst(e.target.value)}
              placeholder={me?.employee_no} />
          </label>
        </details>

        {err && <p className="text-sm text-red-600" role="alert" data-testid="new-ws-error">{err}</p>}

        <div className="flex justify-end pt-1">
          <button type="button" onClick={onClose} className={secondary}>{t('cases.newCase.cancel')}</button>
        </div>
      </div>
    </div>
  )
}
