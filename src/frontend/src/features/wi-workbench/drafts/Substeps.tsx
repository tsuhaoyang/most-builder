// 工時表頁的步驟畫面（ADR-041 §1；原 ADR-040 V3 的子步驟）：步驟 1 工作站、步驟 2 下方的解析結果、
// 步驟 3 物件歸區與計算。輸入（三種輸入＋編輯器）與步驟 4 的表沿用 WiWorkbench 既有的區塊。
// 計算只由 MOST 做（不呼叫 AI）：A 用區域座標、B 用高度門檻；TMU 一律在寫入工時表時由引擎算。
import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useCategories, useWorksheetLayout, useWorksheetObjects, useZoneMutations } from '../distance/api'
import { ApiError } from '../../../shared/api/client'
import { zoneAllowed } from '../../../shared/vocab/kinds'
import { canPublish, useMe } from '../../../shared/auth/useMe'
import { LayoutBlock } from '../distance/LayoutBlock'
import { MsgLine, dynKey, type Msg } from '../distance/DistancePanel'
import { useRowNarr } from '../useRowNarr'
import { useEnsureVocab } from '../api'
import { useComputeDraftDistances, useDraftObjects, useDrafts, useMergeCandidate, useNotSame, type DraftComputeOut, type WiDraft } from './api'
import { draftAsRow } from './logic'
import {
  applyMarquee, applyZoningFilter, blockedForZone, countByKind, filterActive, freshEmptyReason, hitIds, KIND_BUCKETS,
  passedDragThreshold, rangeBetween, rectFromPoints, selectAllIds, stableOrder, type Rect,
} from './zoningSelect'

/** 這些元素裡按下滑鼠不啟動框選（有自己的操作）。 */
const NO_MARQUEE = 'button, select, input, textarea, a, summary, label, [data-no-marquee]'

/** 最近的、真的有捲動條的上層容器；沒有就回 null（改捲視窗）。 */
function scrollParent(el: HTMLElement | null): HTMLElement | null {
  for (let n = el?.parentElement ?? null; n; n = n.parentElement) {
    const oy = getComputedStyle(n).overflowY
    if ((oy === 'auto' || oy === 'scroll') && n.scrollHeight > n.clientHeight + 1) return n
  }
  return null
}

/** 步驟 1：工作站——內嵌 DSX 調整畫面、擷取目前設置存成新版本、歷史版本唯讀（ADR-041 §2.3、§3.5 修訂）。 */
export function StationStep({ worksheetId, editable, lockedNote }: { worksheetId: string; editable: boolean; lockedNote?: string }) {
  const { t } = useTranslation()
  const layout = useWorksheetLayout(worksheetId)
  const sku = layout.data?.sku_id
  return (
    <section className="bg-white rounded-xl border p-4 space-y-2" data-testid="step-station-panel">
      <h2 className="font-semibold">{t('workbench.station.title')}</h2>
      <p className="text-xs text-slate-500">{t('workbench.station.hint')}</p>
      {sku ? <LayoutBlock ws={worksheetId} editable={editable} lockedNote={lockedNote} />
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
  const [pickedRaw, setPicked] = useState<Set<string>>(new Set())
  const [zone, setZone] = useState('')
  const [msg, setMsg] = useState<Msg>(null)
  // 順序固定：後端把「要處理」的排前面，指定／取消指定後那一列會跳到最上面或最下面，人會找不到；改成第一次看到的順序
  // 換一份工時表就重來（上一份的順序不帶過來）
  const seenOrder = useRef<{ worksheetId: string; seen: Map<string, number> }>({ worksheetId, seen: new Map() })
  const all = useMemo(() => {
    if (seenOrder.current.worksheetId !== worksheetId) seenOrder.current = { worksheetId, seen: new Map() }
    return stableOrder(objects.data?.objects ?? [], seenOrder.current.seen)
  }, [objects.data, worksheetId])
  // 勾選只算目前還存在的物件（資料重載後消失的 id 不留著）
  const picked = useMemo(() => {
    const ids = new Set(all.map(o => o.vocab_item_id))
    return new Set([...pickedRaw].filter(id => ids.has(id)))
  }, [pickedRaw, all])
  const objName = (o: { name_zh: string; name_en?: string | null }) => (i18n.resolvedLanguage === 'en' && o.name_en ? o.name_en : o.name_zh)
  // 要處理的：要歸區卻沒歸、歸到類別不符的區域（ADR-043 D1；零件只當到哪裡等時用治具區，不必歸區）
  const todo = (o: (typeof all)[number]) => (o.needs_zone !== false && !o.zone_id) || o.zone_ok === false
  const unassigned = all.filter(todo).length
  // 篩選（ADR-041 §2.5）：全部、待處理（「AI 推定」已移除：推定的位置不再進草稿，ADR-043 D4）
  const [filter, setFilter] = useState<'all' | 'unassigned'>('all')
  // 類別、搜尋（名稱中英）；兩段（這版新出現／沿用）都套用
  const [kinds, setKinds] = useState<ReadonlySet<string>>(new Set(KIND_BUCKETS))
  const [query, setQuery] = useState('')
  const list = applyZoningFilter(all, { kinds, onlyTodo: filter === 'unassigned', query }, todo)
  const filterOn = filterActive({ kinds, onlyTodo: filter === 'unassigned', query })
  const clearFilters = () => { setFilter('all'); setKinds(new Set(KIND_BUCKETS)); setQuery('') }
  const kindCounts = countByKind(all, { onlyTodo: filter === 'unassigned', query }, todo)
  const toggleKind = (k: string) => setKinds(s => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n })
  const fresh = list.filter(o => !o.carried)
  const freshEmpty = freshEmptyReason(all, fresh.length)
  const carried = list.filter(o => o.carried)
  // 沿用區預設收起；有要處理的（例：需重新歸區）就展開
  const [carriedOpenState, setCarriedOpen] = useState<boolean | null>(null)
  const carriedOpen = carriedOpenState ?? carried.some(todo)
  const displayRows = [...fresh, ...(carriedOpen ? carried : [])]
  const displayOrder = displayRows.map(o => o.vocab_item_id)
  // 只對「看得到」的物件動作：被篩掉、或在收起的沿用段裡的勾選都不算
  const shown = new Set(displayOrder)
  const pickedShown = [...picked].filter(id => shown.has(id))
  const pickedKinds = displayRows.filter(o => picked.has(o.vocab_item_id)).map(o => o.kind)
  // 區域選單只列勾選的物件都能歸的區域（零件只能拿料區、工具只能工具區）
  const categories = useCategories()
  const catCode = new Map((categories.data ?? []).map(c => [c.id, c.code]))
  const catsReady = categories.data !== undefined  // 沒載入就不知道區域類型，不能預檢也不能放區
  const zoneChoices = catsReady ? zoneList.filter(z => pickedKinds.every(k => zoneAllowed(k, catCode.get(z.category_id) ?? ''))) : zoneList
  // 勾選改了、原本選的區域放不下時，視同沒選
  const zoneSel = zoneChoices.some(z => z.id === zone) ? zone : ''
  const noCommonZone = catsReady && pickedKinds.length > 0 && zoneList.length > 0 && zoneChoices.length === 0
  const fixtures = objects.data?.fixture_zone_ids ?? []

  async function changeKind(id: string, kind: string) {
    setMsg(null)
    const cur = all.find(o => o.vocab_item_id === id)
    // 改到或改離工具：已核准版本用到的話，系統另建一個新物件給這版與之後用（ADR-043，Howard 2026-12-21）
    if (cur && !cur.candidate && (cur.kind === 'tool') !== (kind === 'tool')
      && !window.confirm(t('masterData.vocab.kindToolWarning'))) return
    // 先不帶 clear_conflicting_zones：後端說會清掉已指定的區域（409）時，先問人，按確定才帶著再送一次
    let clearedCount: number | null = null
    try {
      await m.setKind.mutateAsync({ id, kind, clear: false })
    } catch (e) {
      const det = e instanceof ApiError ? ((e.detail as { detail?: { code?: string; count?: number } } | null)?.detail ?? null) : null
      if (det?.code !== 'VOCAB_KIND_ZONES_CONFLICT') { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
      const name = cur ? objName(cur) : ''
      const kindName = t(dynKey(i18n, 'workbench.substep.kind', kind))
      const zoneName = cur?.zone_id ? (zoneList.find(z => z.id === cur.zone_id)?.name ?? '') : ''
      const count = det.count ?? 1
      if (!window.confirm(t('workbench.substep.kindClearsZonesNamed', { name, kind: kindName, zone: zoneName || '—', count }))) return
      try { await m.setKind.mutateAsync({ id, kind, clear: true }) } catch (e2) {
        setMsg({ kind: 'err', text: resolveErrorMessage(e2, i18n) }); return
      }
      clearedCount = count
    }
    try { await compute.mutateAsync(undefined) } catch { /* 重算失敗不影響改類別；下方「計算」可再試 */ }
    if (clearedCount !== null && cur) {
      const zoneName = cur.zone_id ? (zoneList.find(z => z.id === cur.zone_id)?.name ?? '') : ''
      setMsg({ kind: 'ok', text: t('workbench.substep.kindChangedCleared', {
        name: objName(cur), kind: t(dynKey(i18n, 'workbench.substep.kind', kind)), zone: zoneName || '—', count: clearedCount }) })
    } else {
      setMsg({ kind: 'ok', text: t('workbench.substep.kindChanged') })
    }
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
    // 先檢查：勾選裡有放不進這個區域的，指出是哪幾個（後端也會擋，ZONE_KIND_MISMATCH）
    if (zoneId && catsReady) {
      const z = zoneList.find(x => x.id === zoneId)
      const bad = blockedForZone(all.filter(o => ids.includes(o.vocab_item_id)), catCode.get(z?.category_id ?? '') ?? '')
      if (bad.length) {
        setMsg({ kind: 'err', text: t('workbench.substep.cannotPlace', { zone: z?.name ?? '', names: bad.map(o => objName(o)).join('、') }) })
        return
      }
    }
    try {
      await m.assign.mutateAsync(ids.map(id => ({ vocab_item_id: id, zone_id: zoneId })))
      setPicked(p => { const n = new Set(p); ids.forEach(id => n.delete(id)); return n })  // 只清掉剛處理的；篩掉看不到的勾選保留
    } catch (e) { setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) }); return }
    // 歸區或取消後自動重算待確認的草稿（ADR-041 §2.5）；只由 MOST 算，不呼叫 AI。人填的格位保留
    try {
      await compute.mutateAsync(undefined)
      setMsg({ kind: 'ok', text: t('workbench.substep.assignedComputed', { count: ids.length }) })
    } catch (e) {
      setMsg({ kind: 'warn', text: t('workbench.substep.assignedNotComputed', { count: ids.length, message: resolveErrorMessage(e, i18n) }) })
    }
  }
  // 點一下切換勾選；Shift+點＝上次點的到這次之間「畫面上看得到的」全部勾起來
  const lastClicked = useRef<string | null>(null)
  const pick = (id: string, shift: boolean) => {
    if (shift && lastClicked.current && lastClicked.current !== id && displayOrder.includes(lastClicked.current)) {
      const ids = rangeBetween(displayOrder, lastClicked.current, id)
      setPicked(p => { const n = new Set(p); ids.forEach(x => n.add(x)); return n })
    } else {
      setPicked(p => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n })
    }
    lastClicked.current = id
  }
  // 拖拉框選
  const listRef = useRef<HTMLDivElement>(null)
  const stopDrag = useRef<(() => void) | null>(null)
  const suppressClick = useRef(false)
  const [box, setBox] = useState<Rect | null>(null)
  const [dragging, setDragging] = useState(false)
  // 拖拉中被框到的列（還沒放開）：畫面先高亮、「已勾選 N」先更新，放開後才真的寫進勾選
  const [live, setLive] = useState<{ hit: string[]; mode: 'add' | 'remove' } | null>(null)
  const viewPicked = useMemo(() => (live ? applyMarquee(picked, live.hit, live.mode) : picked), [picked, live])
  useEffect(() => () => stopDrag.current?.(), [])
  function onListMouseDown(e: ReactMouseEvent<HTMLDivElement>) {
    const root = listRef.current
    if (!editable || e.button !== 0 || !root || (e.target as HTMLElement).closest(NO_MARQUEE)) return
    e.preventDefault()  // 不選到文字
    const r0 = root.getBoundingClientRect()
    const start = { x: e.clientX - r0.left, y: e.clientY - r0.top, cx: e.clientX, cy: e.clientY }
    const cur = { x: e.clientX, y: e.clientY, remove: e.ctrlKey || e.metaKey }
    let active = false
    let raf = 0
    const boxNow = (): Rect => {
      const r = root.getBoundingClientRect()  // 捲動後容器位置會變，起點用容器座標才不會漂
      return rectFromPoints(start.x, start.y, cur.x - r.left, cur.y - r.top)
    }
    const hitsOf = (b: Rect): string[] => {
      const r = root.getBoundingClientRect()
      const items = [...root.querySelectorAll<HTMLElement>('[data-zoning-id]')].map(el => {
        const q = el.getBoundingClientRect()
        return { id: el.dataset.zoningId!, rect: { left: q.left - r.left, top: q.top - r.top, right: q.right - r.left, bottom: q.bottom - r.top } }
      })
      return hitIds(b, items)
    }
    const show = () => {  // 框與被框到的列一起更新；被框到的列沒變就不更新 live（少一次重繪）
      const b = boxNow()
      setBox(b)
      const hit = hitsOf(b)
      const mode = cur.remove ? 'remove' : 'add'
      setLive(p => (p && p.mode === mode && p.hit.length === hit.length && p.hit.every((id, i) => id === hit[i]) ? p : { hit, mode }))
    }
    let moved = false  // 滑鼠動過、還沒反映到畫面：由 requestAnimationFrame 每個畫面最多處理一次
    const sp = scrollParent(root)  // 拖拉開始時算一次（每個 frame 都量 computed style 太貴）
    const tick = () => {
      const top = sp ? sp.getBoundingClientRect().top : 0
      const bottom = sp ? sp.getBoundingClientRect().bottom : window.innerHeight
      const edge = 40
      const dy = cur.y < top + edge ? -Math.ceil((top + edge - cur.y) / 3) : cur.y > bottom - edge ? Math.ceil((cur.y - (bottom - edge)) / 3) : 0
      if (dy) { if (sp) sp.scrollTop += dy; else window.scrollBy(0, dy) }
      if (dy || moved) { moved = false; show() }
      raf = requestAnimationFrame(tick)
    }
    const onMove = (ev: MouseEvent) => {
      cur.x = ev.clientX; cur.y = ev.clientY; cur.remove = ev.ctrlKey || ev.metaKey
      if (!active && passedDragThreshold(cur.x - start.cx, cur.y - start.cy)) {
        active = true; setDragging(true); moved = true; raf = requestAnimationFrame(tick)
      }
      if (active) moved = true
    }
    const cleanup = () => {
      window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp)
      cancelAnimationFrame(raf); stopDrag.current = null
    }
    const onUp = (ev: MouseEvent) => {
      cur.x = ev.clientX; cur.y = ev.clientY; cur.remove = ev.ctrlKey || ev.metaKey
      cleanup()
      if (!active) return  // 沒超過 4px：當成點擊，交給原本的 click
      const hit = hitsOf(boxNow())
      setPicked(p => applyMarquee(p, hit, cur.remove ? 'remove' : 'add'))
      suppressClick.current = true  // 放開後瀏覽器還會補一個 click；由 onClickCapture 吃掉一次後重設
      setTimeout(() => { suppressClick.current = false }, 300)  // 保險：沒有 click 補上來（例如放開在別處）時也要重設
      setBox(null); setLive(null); setDragging(false)
    }
    stopDrag.current = () => { cleanup(); setBox(null); setLive(null); setDragging(false) }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }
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
    <li key={o.vocab_item_id} data-zoning-id={o.vocab_item_id} data-picked={viewPicked.has(o.vocab_item_id) ? 'true' : undefined}
      className={`px-2 py-1 flex flex-wrap items-center gap-2 ${editable ? 'cursor-pointer' : ''} ${viewPicked.has(o.vocab_item_id) ? 'bg-blue-50' : ''}`}
      data-testid="zoning-object" data-carried={o.carried ? 'true' : undefined}
      onClick={e => { if (editable && !(e.target as HTMLElement).closest(NO_MARQUEE)) pick(o.vocab_item_id, e.shiftKey) }}>
      {/* 勾選由 onClick 處理（要讀 shiftKey）；onChange 空函式只為了讓 React 把它當受控元件、不報警告 */}
      {editable && <input type="checkbox" checked={viewPicked.has(o.vocab_item_id)} onChange={() => undefined}
        onClick={e => pick(o.vocab_item_id, e.shiftKey)}
        data-testid="zoning-pick" aria-label={objName(o)} />}
      <span className="flex-1">
        {objName(o)}
        {o.candidate && <span className="ml-1 text-xs text-slate-500">{t('workbench.slot.candidateTag')}</span>}
      </span>
      {/* 類別（ADR-043 D1）：候選 analyst 可改；正式詞彙 approver 以上（跨 SKU 共用） */}
      {editable && (o.candidate || canPublish(me))
        ? <select className="text-xs border rounded px-1" value={o.kind} data-testid="zoning-kind"
            aria-label={t('workbench.substep.kindLabel')} disabled={m.setKind.isPending}
            onChange={e => void changeKind(o.vocab_item_id, e.target.value)}>
            {(['part', 'tool', 'place', 'hand'] as const).map(k => <option key={k} value={k}>{t(`workbench.substep.kind.${k}`)}</option>)}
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
        {editable && <p className="text-xs text-slate-500" data-testid="zoning-select-hint">{t('workbench.substep.selectHint')}</p>}
        <div className="flex flex-wrap items-center gap-2 text-xs" data-testid="zoning-filterbar">
          <span className="flex flex-wrap gap-1" role="group" aria-label={t('workbench.substep.kindLabel')}>
            {KIND_BUCKETS.filter(k => k !== 'other' || kindCounts.other > 0).map(k => (
              <button key={k} type="button" aria-pressed={kinds.has(k)} data-testid={`zoning-kind-${k}`} onClick={() => toggleKind(k)}
                title={kinds.has(k) ? t('workbench.substep.kindShownTip') : t('workbench.substep.kindHiddenTip')}
                className={`px-2 py-0.5 rounded-full border ${kinds.has(k) ? 'bg-slate-800 text-white' : 'bg-white text-slate-500 line-through'}`}>
                {/* 開著：✓＋類別；關著：○＋類別＋「已隱藏」；不只靠顏色分辨 */}
                <span aria-hidden="true">{kinds.has(k) ? '✓' : '○'}</span> {t(`workbench.substep.kind.${k}`)} ({kindCounts[k]})
                {!kinds.has(k) && <span className="ml-1 no-underline" data-testid={`zoning-kind-${k}-off`}>{t('workbench.substep.kindHidden')}</span>}
              </button>
            ))}
          </span>
          <input type="search" value={query} onChange={e => setQuery(e.target.value)} data-testid="zoning-search"
            placeholder={t('workbench.substep.searchPlaceholder')} aria-label={t('workbench.substep.searchPlaceholder')}
            className="border rounded px-2 py-0.5 w-48" />
          {filterOn && (
            <button type="button" className="px-2 py-0.5 border rounded bg-white" data-testid="zoning-clear-filter-bar" onClick={clearFilters}>
              {t('workbench.substep.clearFilter')}</button>
          )}
        </div>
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
            <span data-testid="zoning-picked-count">{t('workbench.substep.pickedZoning', { count: viewPicked.size })}</span>
            {picked.size > pickedShown.length && (
              <span className="text-xs text-slate-500" data-testid="zoning-picked-hidden">
                {t('workbench.substep.pickedHidden', { count: picked.size - pickedShown.length })}</span>)}
            <button type="button" className="px-2 py-1 border rounded disabled:opacity-40" data-testid="zoning-pick-all"
              disabled={!selectAllIds(displayRows).length} onClick={() => setPicked(p => { const n = new Set(p); selectAllIds(displayRows).forEach(id => n.add(id)); return n })}>
              {t('workbench.substep.pickAll')}
            </button>
            <button type="button" className="px-2 py-1 border rounded disabled:opacity-40" data-testid="zoning-pick-clear"
              disabled={!picked.size} onClick={() => setPicked(new Set())}>
              {t('workbench.substep.pickClear')}
            </button>
            <select className="border rounded px-1 py-0.5" value={zoneSel} onChange={e => setZone(e.target.value)} data-testid="zoning-zone">
              <option value="">{t('workbench.distance.objects.noZone')}</option>
              {/* 只列這份工時表釘住的設置版本的區域（ADR-041 §3.5 修訂）；選項附 DSX 編號，同名也分得出來 */}
              {zoneChoices.map(z => <option key={z.id} value={z.id}>{`${z.name} · ${z.dsx_zone_code}`}</option>)}
            </select>
            <button type="button" className="px-2 py-1 bg-blue-600 text-white rounded disabled:opacity-40" data-testid="zoning-assign"
              disabled={!catsReady || !pickedShown.length || !zoneSel || m.assign.isPending || compute.isPending} onClick={() => void assign(zoneSel, pickedShown)}>
              {t('workbench.substep.assign')} ({pickedShown.length})
            </button>
            <button type="button" className="px-2 py-1 border rounded disabled:opacity-40" data-testid="zoning-unassign"
              disabled={!pickedShown.length || m.assign.isPending || compute.isPending} onClick={() => void assign(null, pickedShown)}>
              {t('workbench.substep.unassign')} ({pickedShown.length})
            </button>
          </div>
        )}
        {editable && noCommonZone && (
          <p className="text-xs text-amber-700" data-testid="zoning-no-common-zone">
            {t('workbench.substep.noCommonZone', {
              kinds: [...new Set(pickedKinds)].map(k => `${t(dynKey(i18n, 'workbench.substep.kind', k))} ${pickedKinds.filter(x => x === k).length}`).join('、') })}
          </p>
        )}
        {/* ADR-043 D5：這版新出現的先處理；上一版用過的（沿用）收起來，要改再展開 */}
        <div ref={listRef} className={`relative space-y-2 ${dragging ? 'select-none cursor-crosshair' : ''}`} data-testid="zoning-list"
          onMouseDown={onListMouseDown}
          onClickCapture={e => { if (suppressClick.current) { suppressClick.current = false; e.stopPropagation(); e.preventDefault() } }}>
        <h3 className="text-sm font-medium" data-testid="zoning-new-title">{t('workbench.substep.newObjects', { count: fresh.length })}</h3>
        <ul className="text-sm divide-y border rounded" data-testid="zoning-new">
          {fresh.map(objectRow)}
          {fresh.length === 0 && freshEmpty === 'carriedOnly' && (
            <li className="px-2 py-1 text-xs text-slate-400" data-testid="zoning-no-new">{t('workbench.substep.noNewObjects')}</li>)}
          {fresh.length === 0 && freshEmpty === 'filtered' && list.length > 0 && (
            <li className="px-2 py-1 text-xs text-slate-400" data-testid="zoning-no-new-match">{t('workbench.substep.noMatchNew')}</li>)}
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
        {list.length === 0 && all.length === 0 && <p className="px-2 py-1 text-xs text-slate-400" data-testid="zoning-empty">{t('workbench.substep.noObjects')}</p>}
        {list.length === 0 && all.length > 0 && (
          <p className="px-2 py-1 text-sm text-slate-500" data-testid="zoning-no-match">
            {t('workbench.substep.noMatch')}{' '}
            <button type="button" className="underline text-sky-700" data-testid="zoning-clear-filter" onClick={clearFilters}>
              {t('workbench.substep.clearFilter')}</button>
          </p>
        )}
        {box && <div className="absolute pointer-events-none border border-blue-500 bg-blue-500/20" data-testid="zoning-marquee"
          style={{ left: box.left, top: box.top, width: box.right - box.left, height: box.bottom - box.top }} />}
        </div>
      </div>
    </section>
  )
}

/** 子步驟 3 的唯讀清單：這份工時表已寫入的列用到的物件與所在區域（沒有草稿時，人也看得到物件放哪個區域）。
 *  資料來自 GET /worksheets/{id}/objects（含已寫入列；viewer 可讀）。要改區域請在上方處理草稿的物件。 */
export function WorksheetObjectsReadonly({ worksheetId }: { worksheetId: string }) {
  const { t, i18n } = useTranslation()
  const objects = useWorksheetObjects(worksheetId)
  const layout = useWorksheetLayout(worksheetId)
  const zoneName = new Map((layout.data?.layout?.zones ?? []).map(z => [z.id, z.name]))
  const list = (objects.data?.objects ?? []).filter(o => o.kind !== 'hand')
  if (list.length === 0) return null
  const name = (o: { name_zh: string; name_en?: string | null }) => (i18n.resolvedLanguage === 'en' && o.name_en ? o.name_en : o.name_zh)
  const kindLabel = (k: string) => t(`workbench.substep.kind.${k}`, { defaultValue: k })
  return (
    <section className="bg-white rounded-xl border p-4 space-y-2" data-testid="zoning-ws-objects">
      <h3 className="font-medium text-sm">{t('workbench.substep.wsObjectsTitle')}</h3>
      <p className="text-xs text-slate-500">{t('workbench.substep.wsObjectsHint')}</p>
      <ul className="divide-y border rounded text-sm">
        {list.map(o => {
          const zn = o.zone_id ? zoneName.get(o.zone_id) : undefined
          return (
            <li key={o.vocab_item_id} className="px-2 py-1 flex flex-wrap items-center gap-2" data-testid="zoning-ws-object">
              <span className="font-medium">{name(o)}</span>
              <span className="text-xs text-slate-500">{kindLabel(o.kind)}</span>
              <span className={`ml-auto text-xs ${zn ? 'text-slate-700' : 'text-amber-700'}`} data-testid="zoning-ws-object-zone">
                {zn ?? t('workbench.substep.notAssigned')}
              </span>
            </li>
          )
        })}
      </ul>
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
                        <span className="text-slate-500">{t(dynKey(i18n, 'workbench.distance.slot', s.slot))}</span> {slotText(s)}
                      </div>
                    ))}
                    {r.status === 'skipped_confirmed' && <span className="text-slate-400">{t('workbench.substep.skippedConfirmed')}</span>}
                  </td>
                  <td className="pr-2 text-xs">
                    {r.b.map(b => <div key={b.slot} data-testid={`compute-${b.slot}`}><span className="text-slate-500">{t(dynKey(i18n, 'workbench.distance.slot', b.slot))}</span> {bText(b)}</div>)}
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
