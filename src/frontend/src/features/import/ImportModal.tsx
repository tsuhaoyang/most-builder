import { useState, useEffect } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import type { TFunction } from 'i18next'
import { useQueryClient } from '@tanstack/react-query'
import { useUploadImport, useMapColumns, useCreateProfile, useSubmitImport, useCreateParseJob, type UploadOut, type PreviewOut, type PreviewRow, type ProfileOut, type SubmitOut, type MatchOption, type RowMatch } from './api'
import { useWorkspace } from '../../shared/workspace'
import { useWiStore } from '../wi-workbench/store'
import { ApiError } from '../../shared/api/client'
import { guessColumnMap, guessTimeUnit } from './columnGuess'

// ── ADR-025 D10：範本命中的採用判定（前端只渲染後端算好的值，絕不自算 TMU）──────────
// 一列可採用 ⇔ 目前選中的範本選項有後端重算出的 TMU 且無 error。
// computed_tmu === null（＋error）＝命中但算不出（例：無 active 字典）→ 不可採用、不顯示任何數字。
const isAdoptable = (opt: MatchOption | undefined): boolean =>
  !!opt && opt.computed_tmu !== null && opt.error == null
// 取某列「目前選中」的範本選項（最佳命中或其候選之一）
function optionOf(m: RowMatch, tid: string | undefined): MatchOption {
  if (!tid || m.template_id === tid) return m
  return m.candidates.find(c => c.template_id === tid) ?? m
}
const rowMatch = (r: PreviewRow): RowMatch | null => (r.match ?? null)

/** 欄位顯示名在 `importWizard.field.*`；未知欄位沿用原始欄名。 */
const fieldLabel = (t: TFunction, f: string) => t(`importWizard.field.${f}`, { defaultValue: f })
const txt = (v: unknown) => (v === null || v === undefined ? '' : String(v))

const STEP_KEYS = ['upload', 'map', 'preview', 'done'] as const

/**
 * 2026-11-24 起只從工作區以 `drafts` 模式開啟（Howard 選 A）。`submit` 模式與範本採用面板（ADR-025 D10）
 * 已無畫面入口，保留程式供 BL-ENG-21（範本採用搬進工作區）重用；W6 之後再評估刪除。
 *
 * `drafts`（ADR-038 W5）：從工作區開啟。上傳時綁定工時表，欄位對應後建 parse job；每列解析完寫進編輯區，
 * 確認後才寫入工時表。沒有範本採用面板（解析器本身會參考範本）。
 * `submit`（舊流程）：範本採用後直接寫進工時表。
 */
export function ImportModal({ onClose, mode = 'drafts', worksheetId, ruleSetCode, onJobCreated }: {
  onClose: () => void
  mode?: 'submit' | 'drafts'
  worksheetId?: string
  ruleSetCode?: string
  onJobCreated?: (job: { importId: string; jobId: string; total: number }) => void
}) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const drafts = mode === 'drafts'
  const upload = useUploadImport(drafts ? worksheetId : null)
  const createJob = useCreateParseJob()
  const mapCols = useMapColumns()
  const createProfile = useCreateProfile()
  const submit = useSubmitImport()
  const activeWs = useWorkspace(s => s.activeWs)

  const [up, setUp] = useState<UploadOut | null>(null)
  const [sheet, setSheet] = useState(''); const [headerRow, setHeaderRow] = useState(0); const [timeUnit, setTimeUnit] = useState('sec')
  const [colMap, setColMap] = useState<Record<string, number>>({})
  // 自動辨識狀態：autoFields＝仍是自動猜的欄位（使用者一動就移除）；manual＝使用者手選過的欄位（不被覆蓋）；
  // locked＝已套用匯入設定檔，一律以設定檔為準、不再自動辨識。
  const [autoFields, setAutoFields] = useState<Set<string>>(new Set())
  const [manual, setManual] = useState<Set<string>>(new Set())
  const [locked, setLocked] = useState(false)
  const [timeUnitAuto, setTimeUnitAuto] = useState(false)
  const [timeUnitManual, setTimeUnitManual] = useState(false)
  const [preview, setPreview] = useState<PreviewOut | null>(null)
  const [submitted, setSubmitted] = useState<SubmitOut | null>(null)
  const [profileName, setProfileName] = useState(''); const [msg, setMsg] = useState('')

  // ADR-025 D10：逐行採用決定。selected[i]＝該列選中的 template_id；adopted[i]＝是否採用。
  const [selected, setSelected] = useState<Record<number, string>>({})
  const [adopted, setAdopted] = useState<Record<number, boolean>>({})

  // preview 進來時初始化：命中且可算的列預選採用（守則 §2 預選、§7 命中但算不出不放行）
  useEffect(() => {
    if (!preview) { setSelected({}); setAdopted({}); return }
    const sel: Record<number, string> = {}
    const ado: Record<number, boolean> = {}
    preview.rows.forEach((r, i) => {
      const m = rowMatch(r)
      if (m) { sel[i] = m.template_id; ado[i] = isAdoptable(m) }
    })
    setSelected(sel); setAdopted(ado)
  }, [preview])

  const step: 'upload' | 'map' | 'preview' | 'done' =
    submitted ? 'done' :
    preview ? 'preview' :
    up ? 'map' : 'upload'

  const curSheet = up?.sheets.find(s => s.name === sheet)
  const fail = (e: unknown) => setMsg('⚠️ ' + resolveErrorMessage(e, t))

  /** 依目前分頁與表頭列重新猜欄位；手選過的欄位保留，其餘換成新的猜測。 */
  function runGuess(d: UploadOut, sh: string, hr: number, manualSet: Set<string>, prev: Record<string, number>, unitManual: boolean) {
    const header = d.sheets.find(s => s.name === sh)?.grid[hr] ?? []
    const g = guessColumnMap(header, d.target_fields)
    const next: Record<string, number> = {}
    const auto = new Set<string>()
    manualSet.forEach(f => { if (prev[f] !== undefined) next[f] = prev[f] })
    Object.entries(g).forEach(([f, ci]) => { if (!manualSet.has(f)) { next[f] = ci; auto.add(f) } })
    setColMap(next); setAutoFields(auto)
    if (!unitManual) {
      const secCol = next.seconds
      const u = secCol !== undefined && secCol >= 0 ? guessTimeUnit(header[secCol]) : null
      setTimeUnit(u ?? 'sec')  // 猜不出就回預設，不留上一次的猜測
      setTimeUnitAuto(!!u)
    }
  }
  function onSheetChange(sh: string) {
    setSheet(sh)
    if (up && !locked) runGuess(up, sh, headerRow, manual, colMap, timeUnitManual)
  }
  function onHeaderRowChange(hr: number) {
    setHeaderRow(hr)
    if (up && !locked) runGuess(up, sheet, hr, manual, colMap, timeUnitManual)
  }
  function onMapChange(f: string, ci: number) {
    setColMap({ ...colMap, [f]: ci })
    setManual(new Set(manual).add(f))
    setAutoFields(a => { const n = new Set(a); n.delete(f); return n })
  }
  function onTimeUnitChange(u: string) {
    setTimeUnit(u); setTimeUnitAuto(false); setTimeUnitManual(true)
  }

  function onFile(file: File) {
    setMsg('')
    upload.mutate(file, {
      onSuccess: (d) => {
        setUp(d); setPreview(null); setSubmitted(null)
        setSheet(d.suggested_sheet ?? d.sheets[0]?.name ?? '')
        setHeaderRow(d.suggested_header_row ?? 0)
        setManual(new Set()); setLocked(false); setTimeUnitManual(false); setTimeUnitAuto(false)
        runGuess(d, d.suggested_sheet ?? d.sheets[0]?.name ?? '', d.suggested_header_row ?? 0, new Set(), {}, false)
      }, onError: fail,
    })
  }
  function applyProfile(p: ProfileOut) {
    if (p.sheet_hint && up?.sheets.some(s => s.name === p.sheet_hint)) setSheet(p.sheet_hint)
    if (p.header_row != null) setHeaderRow(p.header_row)
    if (p.time_unit) setTimeUnit(p.time_unit)
    setColMap(p.column_map ?? {})
    setLocked(true); setAutoFields(new Set()); setTimeUnitAuto(false)
  }
  function doPreview() {
    if (!up) return
    if ((colMap.description ?? -1) < 0) { setMsg(t('importWizard.needDescription')); return }
    setMsg('')
    mapCols.mutate({ importId: up.import_id, body: { sheet, header_row: headerRow, column_map: cleanMap(colMap), time_unit: timeUnit } },
      { onSuccess: setPreview, onError: fail })
  }
  function saveProfile() {
    if (!profileName.trim()) return
    createProfile.mutate({ name: profileName.trim(), sheet_hint: sheet, header_row: headerRow, column_map: cleanMap(colMap), time_unit: timeUnit },
      { onSuccess: () => setMsg(t('importWizard.profileSaved')), onError: fail })
  }
  // 切換單列採用（只有可採用的列才允許勾選）
  function toggleAdopt(i: number) {
    setAdopted(a => ({ ...a, [i]: !a[i] }))
  }
  // 換候選範本：更新選中的 template_id，並依新選項是否可算重設採用狀態
  // （選了一個範本＝明確表示「要這個」→ 可算就採用；換到算不出的候選則不採用）
  function chooseTemplate(i: number, tid: string) {
    if (!preview) return
    const m = rowMatch(preview.rows[i])
    if (!m) return
    setSelected(s => ({ ...s, [i]: tid }))
    setAdopted(a => ({ ...a, [i]: isAdoptable(optionOf(m, tid)) }))
  }
  // 批次：全部採用／全部不採用（全部採用只作用在可採用的列）
  function adoptAll(v: boolean) {
    if (!preview) return
    const next: Record<number, boolean> = {}
    preview.rows.forEach((r, i) => {
      const m = rowMatch(r)
      if (!m) return
      next[i] = v && isAdoptable(optionOf(m, selected[i]))
    })
    setAdopted(next)
  }
  function startParse() {
    if (!up || !preview || !ruleSetCode) return
    setMsg('')
    createJob.mutate(
      // idempotency：同一次上傳只建一個 job（重按不重複解析）
      { importId: up.import_id, body: { rule_set_code: ruleSetCode, idempotency_key: `workspace:${up.import_id}` } },
      {
        onSuccess: (job) => { onJobCreated?.({ importId: up.import_id, jobId: job.id, total: job.total }); onClose() },
        onError: fail,
      },
    )
  }

  function doSubmit() {
    if (!up || !preview) return
    const wsId = activeWs
    if (!wsId) { setMsg(t('importWizard.needWorksheet')); return }
    setMsg('')
    // 只送「採用」的列，且只送 row_index＋template_id（TMU 一律後端以 active 重算）
    const rowAdoptions = preview.rows.flatMap((_r, i) => {
      const tid = selected[i]
      return adopted[i] && tid ? [{ row_index: i, template_id: tid }] : []
    })
    const baseRevision = useWiStore.getState().revisionNo
    submit.mutate(
      {
        importId: up.import_id,
        body: {
          worksheet_id: wsId,
          row_adoptions: rowAdoptions,
          ...(baseRevision != null ? { base_revision: baseRevision } : {}),
        },
      },
      {
        onSuccess: (d) => {
          setSubmitted(d)
          setMsg('')
          if (typeof d.revision_no === 'number') {
            useWiStore.getState().setRevisionMeta({
              revisionNo: d.revision_no,
              contentHash: d.content_hash ?? null,
            })
          }
          void qc.invalidateQueries({ queryKey: ['worksheet', wsId] })
        },
        onError: (e) => {
          if (e instanceof ApiError && e.status === 409 && e.code === 'WORKSHEET_REVISION_CONFLICT') {
            setMsg(t('importWizard.submitConflict'))
            void qc.invalidateQueries({ queryKey: ['worksheet', wsId] })
            return
          }
          fail(e)
        },
      }
    )
  }

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4" onClick={onClose}>
      <div className="bg-white rounded-xl w-full max-w-4xl max-h-[90vh] overflow-auto" onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between px-4 py-3 border-b sticky top-0 bg-white">
          <h2 className="font-semibold">{t('importWizard.title')}
            <span className="ml-2 text-xs text-slate-400">
              {STEP_KEYS.map((k, i) => (
                <span key={k} className={i === STEP_KEYS.indexOf(step) ? 'text-sky-600 font-medium' : ''}>
                  {i ? ' › ' : ''}{t(`importWizard.step.${k === 'done' ? 'submit' : k}`)}
                </span>
              ))}
            </span>
          </h2>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700 text-xl leading-none">✕</button>
        </div>

        <div className="p-4 space-y-4">
          {step === 'upload' && (
            <div className="space-y-2">
              <p className="text-sm text-slate-600">{t('importWizard.uploadHint')}</p>
              <input type="file" accept=".xlsx" disabled={upload.isPending}
                onChange={e => { const f = e.target.files?.[0]; if (f) onFile(f) }} className="text-sm" />
              {upload.isPending && <p className="text-sm text-slate-500">{t('importWizard.parsing')}</p>}
            </div>
          )}

          {step === 'map' && up && (
            <>
              <div className="flex flex-wrap items-end gap-3 text-sm">
                <label>{t('importWizard.sheetLabel')} <select className="border rounded px-2 py-1" value={sheet} onChange={e => onSheetChange(e.target.value)}>
                  {up.sheets.map(s => <option key={s.name} value={s.name}>{s.name}（{s.n_rows}×{s.n_cols}）</option>)}
                </select></label>
                <label>{t('importWizard.headerRowLabel')}<input type="number" min={0} className="border rounded w-20 px-2 py-1" value={headerRow} onChange={e => onHeaderRowChange(parseInt(e.target.value) || 0)} /></label>
                <label>{t('importWizard.timeUnitLabel')} <select className="border rounded px-2 py-1" value={timeUnit} onChange={e => onTimeUnitChange(e.target.value)}>
                  <option value="sec">{t('importWizard.unitSec')}</option><option value="min">{t('importWizard.unitMin')}</option>
                </select>
                  {timeUnitAuto && <AutoTag testId="auto-guess-time_unit" />}</label>
                {up.profiles.length > 0 && (
                  <label>{t('importWizard.applyProfileLabel')} <select className="border rounded px-2 py-1" defaultValue="" onChange={e => { const p = up.profiles.find(x => x.id === e.target.value); if (p) applyProfile(p) }}>
                    <option value="">—</option>{up.profiles.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select></label>
                )}
              </div>

              {curSheet && (
                <div className="border rounded overflow-auto max-h-52">
                  <table className="text-xs">
                    <tbody>
                      {curSheet.grid.slice(0, 15).map((row, ri) => (
                        <tr key={ri} className={ri === headerRow ? 'bg-amber-100 font-medium' : ''}>
                          <td className="px-1 text-slate-400 border-r">{ri}</td>
                          {row.map((c, ci) => <td key={ci} className="px-1.5 py-0.5 border-r whitespace-nowrap max-w-[140px] truncate">{txt(c)}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div>
                <h3 className="text-sm font-medium mb-1">{t('importWizard.mapTitle')}</h3>
                <div className="grid grid-cols-2 md:grid-cols-3 gap-2 text-sm">
                  {up.target_fields.map(f => (
                    <label key={f} className="flex items-center gap-1">
                      <span className="w-24 text-slate-600">{fieldLabel(t, f)}</span>
                      <select className="border rounded px-1 py-1 flex-1" value={colMap[f] ?? -1}
                        onChange={e => onMapChange(f, parseInt(e.target.value))}>
                        <option value={-1}>—</option>
                        {curSheet && Array.from({ length: curSheet.n_cols }).map((_, ci) => (
                          <option key={ci} value={ci}>{t('importWizard.columnOption', { i: ci, text: txt(curSheet.grid[headerRow]?.[ci]) || t('importWizard.emptyCell') })}</option>
                        ))}
                      </select>
                      {autoFields.has(f) && <AutoTag testId={`auto-guess-${f}`} />}
                    </label>
                  ))}
                </div>
                {up.target_fields.includes('quantity') && (colMap.quantity ?? -1) < 0 && (
                  <p data-testid="quantity-missing-hint" className="mt-1 text-xs text-amber-700">{t('importWizard.quantityMissing')}</p>
                )}
              </div>

              <div className="flex items-center gap-2">
                <button onClick={doPreview} disabled={mapCols.isPending} className="px-3 py-1.5 bg-blue-600 text-white rounded text-sm disabled:opacity-40">{t('importWizard.preview')}</button>
                <button onClick={() => { setUp(null); setMsg('') }} className="px-3 py-1.5 border rounded text-sm">{t('importWizard.reupload')}</button>
                <span className="text-xs text-slate-500">{msg}</span>
              </div>
            </>
          )}

          {step === 'preview' && preview && drafts && (
            <div className="space-y-3 text-sm" data-testid="import-drafts-confirm">
              <Trans i18nKey="importWizard.normalized" values={{ count: preview.n }} components={{ n: <b /> }} />
              <p className="text-slate-600">{t('importWizard.draftsHint')}</p>
              <div className="flex items-center gap-2">
                <button type="button" data-testid="import-start-parse"
                  disabled={createJob.isPending || !up || !ruleSetCode}
                  onClick={startParse}
                  className="px-4 py-2 bg-sky-600 text-white rounded-lg disabled:opacity-50">
                  {createJob.isPending ? t('importWizard.submitting') : t('importWizard.startParse', { count: preview.n })}
                </button>
                <button onClick={() => setPreview(null)} className="px-3 py-1.5 border rounded">{t('importWizard.backToMap')}</button>
                <span className="text-xs text-red-600">{msg}</span>
              </div>
            </div>
          )}

          {step === 'preview' && preview && !drafts && (
            <>
              <div className="text-sm">
                <Trans i18nKey="importWizard.normalized" values={{ count: preview.n }} components={{ n: <b /> }} />
              </div>
              {preview.warnings.length > 0 && (
                <div className="text-xs bg-amber-50 border border-amber-200 rounded p-2 max-h-24 overflow-auto">
                  {t('importWizard.warnings', { count: preview.warnings.length })}<ul className="list-disc ml-4">{preview.warnings.slice(0, 30).map((w, i) => <li key={i}>{w}</li>)}</ul>
                </div>
              )}

              {/* ── ADR-025 D10：逐行自動建模建議（範本命中，IE 核對後才落地）── */}
              <MatchPanel
                rows={preview.rows}
                selected={selected}
                adopted={adopted}
                onToggle={toggleAdopt}
                onChoose={chooseTemplate}
                onAdoptAll={adoptAll}
              />

              {/* 原始資料表僅供「參考」（不涉及採用決定）→ 可截斷至前 100 列並明確標註；
                  真正涉及信任邊界的是上方採用面板，那個一律全渲染。兩表性質不同，區別對待。 */}
              <details className="border rounded">
                <summary className="text-xs text-slate-600 px-2 py-1.5 cursor-pointer select-none">
                  {t('importWizard.rawTable', { cols: preview.fields.length, rows: preview.n })}
                </summary>
                {preview.rows.length > 100 && (
                  <div className="text-[11px] text-amber-700 bg-amber-50 border-t px-2 py-1">
                    {t('importWizard.rawTableNote', { count: preview.n })}
                  </div>
                )}
                <div className="overflow-auto max-h-60 border-t">
                  <table className="text-xs w-full">
                    <thead><tr className="bg-slate-100 text-left">{preview.fields.map(f => <th key={f} className="p-1">{fieldLabel(t, f)}</th>)}</tr></thead>
                    <tbody>
                      {preview.rows.slice(0, 100).map((r, i) => (
                        <tr key={i} className="border-t">{preview.fields.map(f => <td key={f} className="p-1 whitespace-nowrap max-w-[180px] truncate">{txt(r[f])}</td>)}</tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
              <div className="flex flex-wrap items-center gap-2">
                <input className="border rounded px-2 py-1 text-sm" placeholder={t('importWizard.profileNamePlaceholder')} value={profileName} onChange={e => setProfileName(e.target.value)} />
                <button onClick={saveProfile} disabled={createProfile.isPending} className="px-3 py-1.5 bg-emerald-600 text-white rounded text-sm disabled:opacity-40">{t('importWizard.saveProfile')}</button>
                <button onClick={() => setPreview(null)} className="px-3 py-1.5 border rounded text-sm">{t('importWizard.backToMap')}</button>
                <span className="text-xs text-slate-500">{msg}</span>
              </div>
              <div className="border-t pt-3 flex items-center justify-between">
                <div className="text-sm text-slate-600">
                  <Trans i18nKey="importWizard.submittable" values={{ count: preview.n }} components={{ n: <span className="font-medium" /> }} />
                  <span className="ml-2 text-emerald-700" data-testid="adopt-count">
                    {t('importWizard.adoptedCount', { count: preview.rows.filter((_r, i) => adopted[i] && selected[i]).length })}
                  </span>
                  {!activeWs && (
                    <span className="ml-2 text-amber-600">{t('importWizard.noWorksheet')}</span>
                  )}
                </div>
                <button
                  onClick={doSubmit}
                  disabled={submit.isPending || !activeWs}
                  className="px-4 py-2 bg-sky-600 text-white rounded-lg text-sm hover:bg-sky-700 disabled:opacity-50"
                >
                  {submit.isPending ? t('importWizard.submitting') : t('importWizard.submit')}
                </button>
              </div>
            </>
          )}

          {step === 'done' && submitted && (
            <div className="space-y-3 text-sm">
              <div className="p-4 bg-green-50 border border-green-200 rounded-lg">
                <p className="font-medium text-green-800">{t('importWizard.done', { count: submitted.n_rows })}</p>
                <div className="mt-2 text-green-700 space-y-1">
                  <p>{t('importWizard.doneWithAnalysis', { count: submitted.n_with_analysis })}</p>
                  <p>{t('importWizard.doneNeedReview', { count: submitted.n_need_review })}</p>
                </div>
              </div>
              {submitted.warnings.length > 0 && (
                <div className="p-3 bg-amber-50 border border-amber-200 rounded-lg text-amber-800">
                  <p className="font-medium mb-1">{t('importWizard.doneWarnings', { count: submitted.warnings.length })}</p>
                  <ul className="list-disc list-inside space-y-0.5">
                    {submitted.warnings.map((w, i) => <li key={i}>{w}</li>)}
                  </ul>
                </div>
              )}
              <p className="text-slate-500">{t('importWizard.doneNote')}</p>
              <button onClick={onClose} className="px-4 py-2 bg-slate-100 rounded-lg hover:bg-slate-200">
                {t('importWizard.close')}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function AutoTag({ testId }: { testId: string }) {
  const { t } = useTranslation()
  return <span data-testid={testId} className="text-[11px] text-sky-700 whitespace-nowrap">{t('importWizard.autoGuess')}</span>
}

function cleanMap(m: Record<string, number>): Record<string, number> {
  const out: Record<string, number> = {}
  Object.entries(m).forEach(([k, v]) => { if (v >= 0) out[k] = v })
  return out
}

// ── ADR-025 D10：逐行自動建模建議面板 ──────────────────────────────────────────
// 三種列狀態，視覺明確區分（守則 §7 第 8 條「不確定不放行」）：
//   1) 命中且可算    → 綠框、預選採用、顯示後端算的 TMU、可換候選、可取消
//   2) 命中但算不出  → 琥珀/紅錯誤框、不可勾選、顯示 error（例：無 active 字典），**絕不顯示任何 TMU**
//   3) 完全無命中    → 中性灰、標「須手動建模」、不勾選、不套（維持 stub，IE 事後建模）
function MatchPanel({ rows, selected, adopted, onToggle, onChoose, onAdoptAll }: {
  rows: PreviewRow[]
  selected: Record<number, string>
  adopted: Record<number, boolean>
  onToggle: (i: number) => void
  onChoose: (i: number, tid: string) => void
  onAdoptAll: (v: boolean) => void
}) {
  const { t } = useTranslation()
  let nHit = 0, nErr = 0, nManual = 0, nAdopted = 0
  rows.forEach((r, i) => {
    const m = rowMatch(r)
    if (!m) { nManual++; return }
    const opt = optionOf(m, selected[i])
    if (isAdoptable(opt)) { nHit++; if (adopted[i]) nAdopted++ } else nErr++
  })

  return (
    <div data-testid="match-panel" className="border rounded">
      <div className="flex flex-wrap items-center gap-2 px-2.5 py-2 border-b bg-slate-50 text-xs">
        <span className="font-medium text-slate-700">{t('importWizard.matchTitle')}</span>
        <span className="text-emerald-700">{t('importWizard.matchHit', { count: nHit })}</span>
        {nErr > 0 && <span className="text-rose-600">{t('importWizard.matchError', { count: nErr })}</span>}
        <span className="text-slate-500">{t('importWizard.matchManual', { count: nManual })}</span>
        <span className="ml-auto text-slate-500">
          <Trans i18nKey="importWizard.matchAdopted" values={{ count: nAdopted }} components={{ n: <b className="text-emerald-700" /> }} />
        </span>
        <button type="button" onClick={() => onAdoptAll(true)} data-testid="adopt-all"
          className="px-2 py-0.5 border rounded hover:bg-white">{t('importWizard.adoptAll')}</button>
        <button type="button" onClick={() => onAdoptAll(false)} data-testid="adopt-none"
          className="px-2 py-0.5 border rounded hover:bg-white">{t('importWizard.adoptNone')}</button>
      </div>
      <div className="overflow-auto max-h-72">
        <table className="text-xs w-full">
          <thead>
            <tr className="bg-white text-left text-slate-500 border-b sticky top-0">
              <th className="p-1.5 w-10">{t('importWizard.colAdopt')}</th>
              <th className="p-1.5">{t('importWizard.colDescription')}</th>
              <th className="p-1.5">{t('importWizard.colTemplate')}</th>
              <th className="p-1.5 w-14">{t('importWizard.colSeq')}</th>
              <th className="p-1.5 w-16 text-right">TMU</th>
              <th className="p-1.5">{t('importWizard.colHit')}</th>
            </tr>
          </thead>
          <tbody>
            {/* 全渲染（不截斷）：採用/預選/送出都涵蓋全部列，這裡若截斷會讓 >100 列的命中
                被 IE 看不到地自動落盤（ADR-025 §2 明文否決的「自動套用、事後再改」）。 */}
            {rows.map((r, i) => (
              <MatchRow key={i} i={i} row={r} selectedTid={selected[i]} adopted={!!adopted[i]}
                onToggle={onToggle} onChoose={onChoose} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function MatchRow({ i, row, selectedTid, adopted, onToggle, onChoose }: {
  i: number
  row: PreviewRow
  selectedTid: string | undefined
  adopted: boolean
  onToggle: (i: number) => void
  onChoose: (i: number, tid: string) => void
}) {
  const { t } = useTranslation()
  const desc = txt(row.description) || <span className="text-slate-300">{t('importWizard.noDescription')}</span>
  const m = rowMatch(row)

  // 狀態 3：完全無命中 → 中性灰、須手動建模（非錯誤，是預期路徑）
  if (!m) {
    return (
      <tr data-testid={`match-row-${i}`} className="border-t bg-slate-50/60">
        <td className="p-1.5 text-center text-slate-300">—</td>
        <td className="p-1.5 max-w-[220px] truncate">{desc}</td>
        <td className="p-1.5 text-slate-400" colSpan={4}>
          <span data-testid={`match-manual-${i}`} className="inline-flex items-center gap-1">
            <span className="px-1.5 py-0.5 rounded bg-slate-200 text-slate-600">{t('importWizard.manualBadge')}</span>
            {t('importWizard.manualNote')}
          </span>
        </td>
      </tr>
    )
  }

  const opt = optionOf(m, selectedTid)
  const options = [m, ...m.candidates]
  const adoptable = isAdoptable(opt)

  return (
    <tr data-testid={`match-row-${i}`} className={'border-t ' + (adoptable ? '' : 'bg-rose-50/60')}>
      <td className="p-1.5 text-center">
        <input type="checkbox" data-testid={`adopt-checkbox-${i}`}
          checked={adopted} disabled={!adoptable} onChange={() => onToggle(i)}
          className="accent-emerald-600 disabled:opacity-40" />
      </td>
      <td className="p-1.5 max-w-[220px] truncate">{desc}</td>
      <td className="p-1.5">
        {options.length > 1 ? (
          <select data-testid={`match-select-${i}`} value={opt.template_id}
            onChange={e => onChoose(i, e.target.value)}
            className="border rounded px-1 py-0.5 max-w-[180px]">
            {options.map(o => (
              <option key={o.template_id} value={o.template_id}>
                {t('importWizard.candidate', {
                  name: o.template_name_zh,
                  seq: o.seq_kind,
                  tmu: o.computed_tmu !== null
                    ? t('importWizard.candidateTmu', { tmu: o.computed_tmu })
                    : t('importWizard.candidateNoTmu'),
                })}
              </option>
            ))}
          </select>
        ) : (
          <span className="font-medium text-slate-700">{opt.template_name_zh}</span>
        )}
      </td>
      <td className="p-1.5">
        <span className="px-1.5 py-0.5 rounded bg-sky-100 text-sky-700">{opt.seq_kind}</span>
      </td>
      <td className="p-1.5 text-right" data-testid={`match-tmu-${i}`}>
        {opt.computed_tmu !== null
          ? <span className="font-medium tabular-nums">{opt.computed_tmu}</span>
          : <span data-testid={`match-error-${i}`} className="text-rose-600">{t('importWizard.cannotCompute')}</span>}
      </td>
      <td className="p-1.5">
        {adoptable
          ? <span className="text-slate-500">
              {t('importWizard.score', { score: opt.score })}<span className="text-slate-400">{t('importWizard.scoreKeywords', { keywords: opt.matched_keywords.join(t('workbench.listSeparator')) || '—' })}</span>
            </span>
          : <span data-testid={`match-error-msg-${i}`} className="text-rose-600">
              {opt.error ?? t('importWizard.defaultError')}
            </span>}
      </td>
    </tr>
  )
}
