// 工時表頁的步驟畫面（ADR-041 §1；原 ADR-040 V3 的子步驟）：步驟 1 工作站、步驟 2 下方的解析結果、
// 步驟 3 物件歸區與計算。輸入（三種輸入＋編輯器）與步驟 4 的表沿用 WiWorkbench 既有的區塊。
// 計算只由 MOST 做（不呼叫 AI）：A 用區域座標、B 用高度門檻；TMU 一律在寫入工時表時由引擎算。
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useCategories, useWorksheetLayout, useZoneMutations } from '../distance/api'
import { ApiError } from '../../../shared/api/client'
import { zoneAllowed } from '../../../shared/vocab/kinds'
import { canPublish, useMe } from '../../../shared/auth/useMe'
import { LayoutBlock } from '../distance/LayoutBlock'
import { MsgLine, dynKey, type Msg } from '../distance/DistancePanel'
import { useRowNarr } from '../useRowNarr'
import { useEnsureVocab } from '../api'
import { useComputeDraftDistances, useDraftObjects, useDrafts, useMergeCandidate, useNotSame, type DraftComputeOut, type WiDraft } from './api'
import { draftAsRow } from './logic'

/** 步驟 1：工作站——內嵌 DSX 調整畫面、擷取目前設置存成新版本、歷史版本唯讀（ADR-041 §2.3、§3.5 修訂）。 */
export function StationStep({ worksheetId, editable }: { worksheetId: string; editable: boolean }) {
  const { t } = useTranslation()
  const layout = useWorksheetLayout(worksheetId)
  const sku = layout.data?.sku_id
  return (
    <section className="bg-white rounded-xl border p-4 space-y-2" data-testid="step-station-panel">
      <h2 className="font-semibold">{t('workbench.station.title')}</h2>
      <p className="text-xs text-slate-500">{t('workbench.station.hint')}</p>
      {sku ? <LayoutBlock sku={sku} ws={worksheetId} editable={editable} />
        : <p className="text-sm text-slate-400">{t('workbench.drawer.loading')}</p>}
    </section>
  )
}

const open = (d: WiDraft) => d.status === 'pending' || d.status === 'confirmed'

type ObjSnap = Record<string, { text?: string; candidate?: boolean; vocab_id?: string }>
const FIELDS = [['object_vocab_id', 'target'], ['component_vocab_id', 'component'], ['from_vocab_id', 'from'], ['to_vocab_id', 'to']] as const

/** 子步驟 2：解析結果——每列抽出的目標物／元件／從哪裡／到哪裡（文字、是否候選）。句子沒寫的位置留空（ADR-043 D4）。 */
export function ParsedStep({ worksheetId }: { worksheetId: string }) {
  const { t } = useTranslation()
  const drafts = useDrafts(worksheetId)
  const rowNarr = useRowNarr()
  const items = (drafts.data?.items ?? []).filter(open)
  const vocabIds = useMemo(() => items.flatMap(d => FIELDS.map(([f]) => (d.content as Record<string, unknown>)[f] as string | null)), [items])
  useEnsureVocab(vocabIds)
  return (
    <section className="bg-white rounded-xl border p-4 space-y-2" data-testid="substep-parse-panel">
      <h2 className="font-semibold">{t('workbench.substep.parseTitle')}</h2>
      <p className="text-xs text-slate-500">{t('workbench.substep.parseHint')}</p>
      {!items.length && <p className="text-sm text-slate-400" data-testid="parse-empty">{t('workbench.substep.noDrafts')}</p>}
      {items.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">{t('workbench.substep.colMotion')}</th>
              {FIELDS.map(([, k]) => <th key={k}>{t(`workbench.slot.context.${k}`)}</th>)}
            </tr>
          </thead>
          <tbody>
            {items.map(d => {
              const objs = ((d.parse_snapshot as { objects?: ObjSnap } | null)?.objects ?? {}) as ObjSnap
              return (
                <tr key={d.id} className="border-t align-top" data-testid="parse-row">
                  <td className="py-1 pr-2">{rowNarr(draftAsRow(d)) || '—'}</td>
                  {FIELDS.map(([f, k]) => {
                    const o = objs[f]
                    return (
                      <td key={k} className="pr-2" data-testid={`parse-${k}`}>
                        {o?.text ?? <span className="text-slate-300">—</span>}
                        {o?.candidate && <span className="ml-1 text-xs text-slate-500">{t('workbench.slot.candidateTag')}</span>}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </section>
  )
}

/** 子步驟 3：物件歸區——頂部是區域設定與 DSX 同步（按 SKU，只需設一次），下方是這份輸入用到的物件，複選後一次歸區。 */
export function ZoningStep({ worksheetId, editable, onGoStation }: {
  worksheetId: string; editable: boolean; onGoStation: () => void
}) {
  const { t, i18n } = useTranslation()
  const objects = useDraftObjects(worksheetId)
  const { data: me } = useMe()
  const layout = useWorksheetLayout(worksheetId)
  const compute = useComputeDraftDistances(worksheetId)
  const zoneList = layout.data?.layout?.zones ?? []
  const m = useZoneMutations(worksheetId)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [zone, setZone] = useState('')
  const [msg, setMsg] = useState<Msg>(null)
  const all = objects.data?.objects ?? []
  // 要處理的：要歸區卻沒歸、歸到類別不符的區域（ADR-043 D1；零件只當到哪裡等時用治具區，不必歸區）
  const todo = (o: (typeof all)[number]) => (o.needs_zone !== false && !o.zone_id) || o.zone_ok === false
  const unassigned = all.filter(todo).length
  // 篩選（ADR-041 §2.5）：全部、待處理（「AI 推定」已移除：推定的位置不再進草稿，ADR-043 D4）
  const [filter, setFilter] = useState<'all' | 'unassigned'>('all')
  const list = all.filter(o => filter === 'all' || todo(o))
  // 只對看得到的物件動作（切了篩選，看不到的勾選不算）
  const shown = new Set(list.map(o => o.vocab_item_id))
  const pickedShown = [...picked].filter(id => shown.has(id))
  // 區域選單只列勾選的物件都能歸的區域（零件只能拿料區、工具只能工具區）
  const categories = useCategories()
  const catCode = new Map((categories.data ?? []).map(c => [c.id, c.code]))
  const pickedKinds = all.filter(o => pickedShown.includes(o.vocab_item_id)).map(o => o.kind)
  const zoneChoices = zoneList.filter(z => pickedKinds.every(k => zoneAllowed(k, catCode.get(z.category_id) ?? '')))
  const fixtures = objects.data?.fixture_zone_ids ?? []

  async function changeKind(id: string, kind: string) {
    setMsg(null)
    const cur = all.find(o => o.vocab_item_id === id)
    // 改到或改離工具：已核准版本用到的話，系統另建一個新物件給這版與之後用（ADR-043，Howard 2026-12-21）
    if (cur && !cur.candidate && (cur.kind === 'tool') !== (kind === 'tool')
      && !window.confirm(t('masterData.vocab.kindToolWarning'))) return
    try {
      await m.setKind.mutateAsync({ id, kind, clear: false })
    } catch (e) {
      const det = e instanceof ApiError ? ((e.detail as { detail?: { code?: string; count?: number } } | null)?.detail ?? null) : null
      if (det?.code !== 'VOCAB_KIND_ZONES_CONFLICT') { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
      if (!window.confirm(t('workbench.substep.kindClearsZones', { count: det.count ?? 1 }))) return
      try { await m.setKind.mutateAsync({ id, kind, clear: true }) } catch (e2) {
        setMsg({ kind: 'err', text: resolveErrorMessage(e2, i18n) }); return
      }
    }
    try { await compute.mutateAsync(undefined) } catch { /* 重算失敗不影響改類別；下方「計算」可再試 */ }
    setMsg({ kind: 'ok', text: t('workbench.substep.kindChanged') })
  }

  async function setFixture(zoneId: string) {
    setMsg(null)
    try {
      await m.defaultFixture.mutateAsync(zoneId || null)
      await compute.mutateAsync(undefined)
      setMsg({ kind: 'ok', text: t('workbench.substep.fixtureSet') })
    } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }) }
  }

  async function assign(zoneId: string | null, ids: string[]) {
    setMsg(null)
    try {
      await m.assign.mutateAsync(ids.map(id => ({ vocab_item_id: id, zone_id: zoneId })))
      setPicked(new Set())
    } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
    // 歸區或取消後自動重算待確認的草稿（ADR-041 §2.5）；只由 MOST 算，不呼叫 AI。人填的格位保留
    try {
      await compute.mutateAsync(undefined)
      setMsg({ kind: 'ok', text: t('workbench.substep.assignedComputed', { count: ids.length }) })
    } catch (e) {
      setMsg({ kind: 'warn', text: t('workbench.substep.assignedNotComputed', { count: ids.length, message: resolveErrorMessage(e, i18n) }) })
    }
  }
  const toggle = (id: string) => setPicked(p => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const fresh = list.filter(o => !o.carried)
  const carried = list.filter(o => o.carried)
  // 沿用區預設收起；有要處理的（例：需重新歸區）就展開
  const [carriedOpenState, setCarriedOpen] = useState<boolean | null>(null)
  const carriedOpen = carriedOpenState ?? carried.some(todo)
  const merge = useMergeCandidate(worksheetId)
  const notSame = useNotSame(worksheetId)
  async function sameAs(candidateId: string, intoId: string) {
    setMsg(null)
    try {
      await merge.mutateAsync({ id: candidateId, into: intoId })
    } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
    setPicked(p => { const n = new Set(p); n.delete(candidateId); return n })  // 被併掉的不再勾選
    try {
      await compute.mutateAsync(undefined)
      setMsg({ kind: 'ok', text: t('workbench.substep.similarMerged') })
    } catch (e) {
      setMsg({ kind: 'warn', text: t('workbench.substep.similarMergedNotComputed', { message: resolveErrorMessage(e, i18n) }) })
    }
  }
  async function markNotSame(a: string, b: string) {
    setMsg(null)
    try { await notSame.mutateAsync({ vocab_item_id: a, other_vocab_item_id: b }) } catch (e) {
      setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) })
    }
  }
  // 一列物件（ADR-043 D1、D5）
  const objectRow = (o: (typeof all)[number]) => (
    <li key={o.vocab_item_id} className="px-2 py-1 flex flex-wrap items-center gap-2" data-testid="zoning-object" data-carried={o.carried ? 'true' : undefined}>
      {editable && <input type="checkbox" checked={picked.has(o.vocab_item_id)} onChange={() => toggle(o.vocab_item_id)}
        data-testid="zoning-pick" aria-label={i18n.resolvedLanguage === 'en' && o.name_en ? o.name_en : o.name_zh} />}
      <span className="flex-1">
        {i18n.resolvedLanguage === 'en' && o.name_en ? o.name_en : o.name_zh}
        {o.candidate && <span className="ml-1 text-xs text-slate-500">{t('workbench.slot.candidateTag')}</span>}
      </span>
      {/* 類別（ADR-043 D1）：候選 analyst 可改；正式詞彙 approver 以上（跨 SKU 共用） */}
      {editable && (o.candidate || canPublish(me))
        ? <select className="text-xs border rounded px-1" value={o.kind} data-testid="zoning-kind"
            aria-label={t('workbench.substep.kindLabel')} disabled={m.setKind.isPending}
            onChange={e => void changeKind(o.vocab_item_id, e.target.value)}>
            {(['part', 'tool', 'place'] as const).map(k => <option key={k} value={k}>{t(`workbench.substep.kind.${k}`)}</option>)}
          </select>
        : <span className="text-xs px-1 rounded bg-slate-100 text-slate-600" data-testid="zoning-kind">
            {t(dynKey(i18n, 'workbench.substep.kind', o.kind))}</span>}
      <span className="text-xs text-slate-400">
        {t('workbench.substep.usage', { roles: o.roles.map(r => t(`workbench.substep.role.${r}`)).join('/'), count: o.draft_count })}
      </span>
      <span className={`text-xs ${o.zone_ok === false ? 'text-red-700' : o.zone_id || o.needs_zone === false ? 'text-slate-600' : 'text-amber-700'}`}
        data-testid="zoning-zone-name" title={o.needs_zone === false ? t('workbench.substep.usesFixtureHint') : undefined}>
        {o.zone_id ? (zoneList.find(z => z.id === o.zone_id)?.name ?? '—')
          : o.needs_zone === false ? t('workbench.substep.usesFixture') : t('workbench.substep.notAssigned')}
        {o.zone_ok === false && ` · ${t('workbench.substep.rezone')}`}
      </span>
      {o.similar && o.similar.length > 0 && (
        <span className="basis-full pl-6 text-xs text-sky-800 flex flex-wrap items-center gap-2" data-testid="zoning-similar">
          {o.similar.map(sm => (
            <span key={sm.vocab_item_id} className="flex items-center gap-1">
              {t('workbench.substep.similarAsk', { name: i18n.resolvedLanguage === 'en' && sm.name_en ? sm.name_en : sm.name_zh })}
              {editable && sm.mergeable && (
                <button type="button" className="px-1.5 border rounded" data-testid="zoning-similar-yes"
                  disabled={merge.isPending} onClick={() => void sameAs(o.vocab_item_id, sm.vocab_item_id)}>
                  {t('workbench.substep.similarYes')}</button>)}
              {editable && !sm.mergeable && <span className="text-slate-500">{t('workbench.substep.similarMasterData')}</span>}
              {editable && (
                <button type="button" className="px-1.5 border rounded" data-testid="zoning-similar-no"
                  disabled={notSame.isPending} onClick={() => void markNotSame(o.vocab_item_id, sm.vocab_item_id)}>
                  {t('workbench.substep.similarNo')}</button>)}
            </span>
          ))}
        </span>
      )}
    </li>
  )

  return (
    <section className="bg-white rounded-xl border p-4 space-y-4" data-testid="substep-zoning-panel">
      {layout.data && !layout.data.layout && (
        <p className="text-sm text-amber-700" data-testid="zoning-no-layout">
          {t('workbench.station.needLayout')}{' '}
          <button type="button" className="underline" onClick={onGoStation}>{t('workbench.station.goStation')}</button>
        </p>
      )}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="font-semibold">{t('workbench.substep.zoningTitle')}</h2>
          <span className="text-xs text-slate-500" data-testid="zoning-counts">
            {t('workbench.substep.zoningCounts', { total: all.length, unassigned })}
          </span>
          <span className="flex gap-1 text-xs" role="tablist" data-testid="zoning-filters">
            {([['all', all.length], ['unassigned', unassigned]] as const).map(([f, n]) => (
              <button key={f} type="button" role="tab" aria-selected={filter === f} data-testid={`zoning-filter-${f}`}
                onClick={() => setFilter(f)}
                className={`px-2 py-0.5 rounded-full border ${filter === f ? 'bg-slate-800 text-white' : 'bg-white'}`}>
                {t(`workbench.substep.zoningFilter.${f}`)} ({n})
              </button>
            ))}
          </span>
        </div>
        <p className="text-xs text-slate-500">{t('workbench.substep.zoningHint')}</p>
        {(objects.data?.drafts_without_object ?? 0) > 0 && (
          <p className="text-xs text-slate-500" data-testid="zoning-no-object">
            {t('workbench.substep.noObjectDrafts', { count: objects.data!.drafts_without_object })}
          </p>
        )}
        <MsgLine msg={msg} id="zoning-msg" />
        {fixtures.length > 1 && (
          <label className="flex flex-wrap items-center gap-2 text-sm" data-testid="zoning-fixture">
            <span>{t('workbench.substep.defaultFixture')}</span>
            <select className="border rounded px-1 py-0.5" value={objects.data?.default_fixture_zone_id ?? ''}
              disabled={!editable || m.defaultFixture.isPending} data-testid="zoning-fixture-select"
              onChange={e => void setFixture(e.target.value)}>
              <option value="">{t('workbench.substep.defaultFixtureNone')}</option>
              {zoneList.filter(z => fixtures.includes(z.id)).map(z => (
                <option key={z.id} value={z.id}>{`${z.name} · ${z.dsx_zone_code}`}</option>))}
            </select>
            <span className="text-xs text-slate-500">{t('workbench.substep.defaultFixtureHint')}</span>
          </label>
        )}
        {editable && list.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>{t('workbench.substep.picked', { count: pickedShown.length })}</span>
            <select className="border rounded px-1 py-0.5" value={zone} onChange={e => setZone(e.target.value)} data-testid="zoning-zone">
              <option value="">{t('workbench.distance.objects.noZone')}</option>
              {/* 只列這份工時表釘住的設置版本的區域（ADR-041 §3.5 修訂）；選項附 DSX 編號，同名也分得出來 */}
              {zoneChoices.map(z => <option key={z.id} value={z.id}>{`${z.name} · ${z.dsx_zone_code}`}</option>)}
            </select>
            <button type="button" className="px-2 py-1 bg-blue-600 text-white rounded disabled:opacity-40" data-testid="zoning-assign"
              disabled={!pickedShown.length || !zone || m.assign.isPending || compute.isPending} onClick={() => void assign(zone, pickedShown)}>
              {t('workbench.substep.assign')}
            </button>
            <button type="button" className="px-2 py-1 border rounded disabled:opacity-40" data-testid="zoning-unassign"
              disabled={!pickedShown.length || m.assign.isPending || compute.isPending} onClick={() => void assign(null, pickedShown)}>
              {t('workbench.substep.unassign')}
            </button>
          </div>
        )}
        {/* ADR-043 D5：這版新出現的先處理；上一版用過的（沿用）收起來，要改再展開 */}
        <h3 className="text-sm font-medium" data-testid="zoning-new-title">{t('workbench.substep.newObjects', { count: fresh.length })}</h3>
        <ul className="text-sm divide-y border rounded" data-testid="zoning-new">
          {fresh.map(objectRow)}
          {fresh.length === 0 && <li className="px-2 py-1 text-xs text-slate-400">{t('workbench.substep.noNewObjects')}</li>}
        </ul>
        {carried.length > 0 && (
          <details className="text-sm" data-testid="zoning-carried" open={carriedOpen}
            onToggle={e => setCarriedOpen((e.target as HTMLDetailsElement).open)}>
            <summary className="cursor-pointer select-none font-medium">
              {t('workbench.substep.carriedObjects', { count: carried.length, todo: carried.filter(todo).length })}
            </summary>
            <ul className="divide-y border rounded mt-1">{carried.map(objectRow)}</ul>
          </details>
        )}
        {list.length === 0 && <p className="px-2 py-1 text-xs text-slate-400">{t('workbench.substep.noObjects')}</p>}
      </div>
    </section>
  )
}

type Row = DraftComputeOut['rows'][number]
type SlotJson = Row['slots'][number]
type BJson = Row['b'][number]

/** 子步驟 4：計算——按一次，把 A（區域座標）與 B（高度門檻）填進待確認的草稿；列出每格的結果與原因。 */
export function ComputeStep({ worksheetId, editable, onDone }: { worksheetId: string; editable: boolean; onDone: () => void }) {
  const { t, i18n } = useTranslation()
  const drafts = useDrafts(worksheetId)
  const rowNarr = useRowNarr()
  const compute = useComputeDraftDistances(worksheetId)
  const [msg, setMsg] = useState<Msg>(null)
  const byId = useMemo(() => new Map((drafts.data?.items ?? []).map(d => [d.id, d])), [drafts.data])
  // 已存的計算結果（重新整理後也看得到）：取 parse_snapshot.distance
  const rows: Row[] = useMemo(() => {
    if (compute.data) return compute.data.rows
    return (drafts.data?.items ?? []).filter(d => d.status === 'pending').flatMap(d => {
      const dist = (d.parse_snapshot as { distance?: { slots?: unknown[]; b?: unknown[] } } | null)?.distance
      return dist ? [{ draft_id: d.id, status: 'computed' as const, distance_status: (d.content as { distance_status?: Row['distance_status'] }).distance_status ?? null,
        slots: (dist.slots ?? []) as Row['slots'], b: (dist.b ?? []) as Row['b'] }] : []
    })
  }, [compute.data, drafts.data])
  const pending = (drafts.data?.items ?? []).filter(d => d.status === 'pending').length

  async function run() {
    setMsg(null)
    try {
      const r = await compute.mutateAsync(undefined)
      const done = r.rows.filter(x => x.status === 'computed')
      const ok = done.filter(x => x.distance_status === 'confirmed').length
      setMsg({ kind: ok === done.length ? 'ok' : 'warn', text: t('workbench.substep.computed', { count: done.length, ok }) })
    } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }) }
  }
  const slotText = (s: SlotJson) => {
    if (s.status === 'suggested' || s.status === 'kept_manual') {
      const base = `${s.distance_cm ?? '—'} cm${s.field === 'foot_cm' ? t('workbench.substep.foot') : ''}`
      return s.status === 'kept_manual' ? `${t('workbench.substep.keptManual')}` : base
    }
    return t(dynKey(i18n, 'workbench.distance.reason', s.reason ?? s.status))
  }
  const bText = (b: BJson) => {
    if (b.status === 'suggested') {
      const code = t(dynKey(i18n, 'workbench.substep.bCode', b.b_code))
      return `${code}${b.applied ? '' : ` ${t('workbench.substep.keptManual')}`} (z=${b.z_cm} cm)`
    }
    if (b.status === 'needs_ie') return `${t('workbench.substep.bOverhead')} (z=${b.z_cm})`
    if (b.status === 'unchanged') return t('workbench.substep.bUnchanged')
    return t(dynKey(i18n, 'workbench.distance.reason', b.reason ?? b.status))
  }
  return (
    <section className="bg-white rounded-xl border p-4 space-y-2" data-testid="substep-compute-panel">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-semibold">{t('workbench.substep.computeTitle')}</h2>
        {editable && (
          <button type="button" className="ml-auto px-3 py-1.5 bg-blue-600 text-white rounded text-sm disabled:opacity-40"
            data-testid="compute-run" disabled={!pending || compute.isPending} onClick={() => void run()}>
            {compute.isPending ? t('workbench.substep.computing') : t('workbench.substep.computeRun', { count: pending })}
          </button>
        )}
      </div>
      <p className="text-xs text-slate-500">{t('workbench.substep.computeHint')}</p>
      <MsgLine msg={msg} id="compute-msg" />
      {rows.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">{t('workbench.substep.colMotion')}</th>
              <th>A</th><th>B</th><th>{t('workbench.substep.colStatus')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(r => {
              const d = byId.get(r.draft_id)
              return (
                <tr key={r.draft_id} className="border-t align-top" data-testid="compute-row" data-status={r.distance_status ?? ''}>
                  <td className="py-1 pr-2">{d ? rowNarr(draftAsRow(d)) || '—' : '—'}</td>
                  <td className="pr-2 text-xs">
                    {r.slots.map(s => (
                      <div key={s.slot} data-testid={`compute-${s.slot}`}>
                        <span className="font-mono">{s.slot}</span> {slotText(s)}
                      </div>
                    ))}
                    {r.status === 'skipped_confirmed' && <span className="text-slate-400">{t('workbench.substep.skippedConfirmed')}</span>}
                  </td>
                  <td className="pr-2 text-xs">
                    {r.b.map(b => <div key={b.slot} data-testid={`compute-${b.slot}`}><span className="font-mono">{b.slot}</span> {bText(b)}</div>)}
                  </td>
                  <td className="text-xs">{r.distance_status ? t(`workbench.distance.status.${r.distance_status}`) : t('workbench.substep.notDone')}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      {rows.length > 0 && (
        <button type="button" className="text-sm text-sky-700 underline" data-testid="compute-to-review" onClick={onDone}>
          {t('workbench.substep.toReview')}
        </button>
      )}
    </section>
  )
}
