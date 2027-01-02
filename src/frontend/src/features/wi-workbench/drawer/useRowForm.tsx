// 兩個抽屜共用的編輯狀態：只記「使用者改過的欄位」，沒改的一律跟著列的最新內容（重算、存檔後退回、別處的修改）。
// 同一欄兩邊都改了就列為衝突，由使用者選要留哪一個；選回目前值＝沒改。
import { useCallback, useEffect, useMemo, useState, type SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { mDistances, zeroDistance, type CycleState } from '../cycle'

export type DistanceChoice = '' | 'manual' | 'not_applicable' | 'confirmed'
export interface RowForm { id: string; cur: CycleState; wiGroup: string; distance: DistanceChoice
  /** 存著「手動」、但距離是標「無距離」清成 0 的：清之前的內容（改回未標示時還原） */
  was?: CycleState }

/** 攤平成一欄一個值：格位逐項、物件與位置逐欄（缺欄位當空字串）。 */
export function flat(f: RowForm): Record<string, unknown> {
  const { nv, ...slots } = f.cur
  return { ...slots, 'nv.obj': nv.obj ?? '', 'nv.from': nv.from ?? '', 'nv.to': nv.to ?? '',
    'nv.component': nv.component ?? '', 'nv.where': nv.where ?? '', wiGroup: f.wiGroup.trim(), distance: f.distance }
}
function withValues(f: RowForm, v: Record<string, unknown>): RowForm {
  const out = { ...f, cur: { ...f.cur, nv: { ...f.cur.nv } } }
  for (const [k, x] of Object.entries(v)) {
    if (k === 'wiGroup' || k === 'distance') Object.assign(out, { [k]: x })
    else Object.assign(k.startsWith('nv.') ? out.cur.nv : out.cur, { [k.replace('nv.', '')]: x })
  }
  return out
}
/** 畫面上看到的：標著「此動作無距離」時距離一律是 0。底下仍留著原本的值（取消標記、或說明「原本多少」要用）。 */
const shown = (f: RowForm): RowForm => (f.distance === 'not_applicable' ? { ...f, cur: zeroDistance(f.cur) } : f)
const SLOTS = ['a0', 'a3', 'a6', 'm'] as const
type Slot = (typeof SLOTS)[number]
const distanceOf = (c: CycleState, k: Slot): number[] => (k === 'm' ? mDistances(c.m) : [c[k].reach, c[k].foot])
/** 把 `to` 這幾格的距離換成 `from` 的；M 換了動作就不換（舊動作的距離不適用）。 */
function takeDistances(to: CycleState, from: CycleState, slots: readonly Slot[]): CycleState {
  const out = { ...to }
  for (const k of slots) {
    if (k !== 'm') out[k] = { ...to[k], reach: from[k].reach, foot: from[k].foot }
    else if (to.m.verb === from.m.verb) out.m = { ...to.m, distance: from.m.distance, ...(from.m.all ? { all: from.m.all } : {}) }
  }
  return out
}
const zeroSlots = (c: CycleState) => SLOTS.filter(k => !distanceOf(c, k).some(x => x > 0))
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** 列的內容從 `base` 變成 `latest`：沒改過的欄位換成最新值，改過的保留；兩邊都改而且不同的列在 `conflicts`。 */
export function rebase(base: RowForm, mine: RowForm, latest: RowForm): { form: RowForm; conflicts: string[] } {
  if (same(flat(base), flat(mine))) return { form: latest, conflicts: [] }
  const [b, m, l] = [flat(base), flat(mine), flat(latest)]
  const keys = Object.keys(l)
  const conflicts = keys.filter(k => !same(m[k], b[k]) && !same(l[k], b[k]) && !same(m[k], l[k]))
  const untouched = keys.filter(k => same(m[k], b[k]))
  return { form: withValues(mine, Object.fromEntries(untouched.map(k => [k, l[k]]))), conflicts }
}

/** 欄位 → `workbench.drawer.field` 的鍵（格位各項都算「格位」）。 */
const LABELS: Record<string, string> = { handCode: 'hand', freq: 'frequency', wiGroup: 'wi_group', distance: 'distance_status', simoGroup: 'other',
  'nv.obj': 'object_vocab_id', 'nv.from': 'from_vocab_id', 'nv.to': 'to_vocab_id', 'nv.where': 'to_vocab_id', 'nv.component': 'component_vocab_id' }

/**
 * 距離狀態的切換：標「無距離」只遮住（底下的值還在）；改「手動」＝保留切換當下畫面上的距離；改回未標示＝放回標「無距離」之前的距離。
 * - `back`：現在是「手動」時，標「無距離」之前的內容（這次改的，或上次存的 `RowForm.was`）。人後來改過的格位跟著改，不會放回更早的值。
 * - `seen`：這次從「無距離」改成「手動」，目前的 0 是人看著認可的。
 * - `lent`：本來就存著「手動、0」，改未標示時放回的格位；沒套用又選回「手動」要回到 0（等於沒動過）。
 */
interface State { base: RowForm; mine: RowForm; conflicts: string[]; back: CycleState | null; seen: boolean; lent: Slot[] }
const fresh = (f: RowForm): State => ({ base: f, mine: f, conflicts: [], back: f.was ?? null, seen: false, lent: [] })

/** 換距離狀態；純函式。 */
function switchDistance(p: State, now: DistanceChoice): State {
  const was = p.mine.distance
  const to = (cur: CycleState, over: Partial<State> = {}): State => ({ ...p, ...over, mine: { ...p.mine, distance: now, cur } })
  if (now === was) return p
  if (now === 'manual') {
    if (was === 'not_applicable') return to(zeroDistance(p.mine.cur), { back: p.mine.cur, seen: true, lent: [] })
    return to(takeDistances(p.mine.cur, zeroDistance(p.mine.cur), p.lent), { lent: [] })
  }
  if (was !== 'manual' || !p.back) return to(p.mine.cur)
  const slots = zeroSlots(p.mine.cur)
  const cur = takeDistances(p.mine.cur, p.back, slots)
  return to(cur, { seen: false, lent: p.base.distance === 'manual' ? slots.filter(k => !distanceOf(p.base.cur, k).some(x => x > 0) && distanceOf(cur, k).some(x => x > 0)) : [] })
}
/** 兩邊又相同的欄位不再是衝突。 */
const settled = (s: State): State => {
  const [m, b] = [flat(s.mine), flat(s.base)]
  return { ...s, conflicts: s.conflicts.filter(k => !same(m[k], b[k])) }
}

export function useRowForm(latest: RowForm | null) {
  const [s, setS] = useState<State | null>(null)
  const latestKey = latest ? JSON.stringify([latest.id, flat(latest)]) : ''
  // 送出期間可能已經換到別列：不是目前這一列就不管
  const load = useCallback((f: RowForm) => setS(p => (p?.mine.id === f.id ? fresh(f) : p)), [])
  useEffect(() => {
    if (!latest) return
    setS(p => {
      if (!p || p.base.id !== latest.id) return fresh(latest)
      if (same(flat(p.base), flat(latest))) return p
      const r = rebase(p.base, p.mine, latest)
      return settled({ ...p, back: p.seen ? p.back : latest.was ?? null, base: latest, mine: r.form, conflicts: [...new Set([...p.conflicts, ...r.conflicts])] })
    })
  }, [latestKey])  // eslint-disable-line react-hooks/exhaustive-deps
  const ready = !!s && s.mine.id === latest?.id
  return {
    form: ready ? shown(s.mine) : null,
    /** 沒有清成 0 的內容：標「無距離」的草稿送這個，由後端清並記下原值 */
    raw: ready ? s.mine.cur : null,
    /** 畫面上被清成 0 之前的內容 */
    hidden: !ready ? null : s.mine.distance === 'not_applicable' ? s.mine.cur : s.mine.distance === 'manual' ? s.back : null,
    /** 標了「無距離」還沒存就改標「手動」：目前的 0 是人看著認可的 */
    distancesSeen: ready && s.seen,
    dirty: ready && !same(flat(s.mine), flat(s.base)),
    distanceChanged: ready && s.mine.distance !== s.base.distance,
    conflicts: ready ? s.conflicts : [],
    load,
    setCur: useCallback((a: SetStateAction<CycleState>) =>
      setS(p => {
        if (!p) return p
        const old = shown(p.mine).cur
        const next = typeof a === 'function' ? a(old) : a
        if (p.mine.distance === 'not_applicable') return settled({ ...p, mine: { ...p.mine, cur: takeDistances(next, p.mine.cur, SLOTS) } })
        // 人改過距離的格位：以人改的為準，之後切換狀態不再放回或清掉
        const touched = SLOTS.filter(k => !same(distanceOf(old, k), distanceOf(next, k)) || (k === 'm' && old.m.verb !== next.m.verb))
        return settled({ ...p, mine: { ...p.mine, cur: next }, back: p.back && takeDistances(p.back, next, touched), lent: p.lent.filter(k => !touched.includes(k)) })
      }), []),
    edit: (v: Partial<Pick<RowForm, 'wiGroup' | 'distance'>>) => setS(p => {
      if (!p) return p
      const q = v.distance === undefined ? p : switchDistance(p, v.distance)
      return settled(v.wiGroup === undefined ? q : { ...q, mine: { ...q.mine, wiGroup: v.wiGroup } })
    }),
    resolve: (useNew: boolean) => setS(p => p && { ...p, conflicts: [], mine: !useNew ? p.mine
      : withValues(p.mine, Object.fromEntries(p.conflicts.map(k => [k, flat(p.base)[k]]))) }),
  }
}

/** 正在改的欄位剛在別處更新過：先選要用哪一個，才能套用。 */
export function ConflictNote({ conflicts, resolve }: { conflicts: string[]; resolve: (useNew: boolean) => void }) {
  const { t } = useTranslation()
  const fields = useMemo(() => [...new Set(conflicts.map(k => LABELS[k] ?? 'cycle'))], [conflicts])
  if (!fields.length) return null
  return (
    <div role="alert" className="flex flex-wrap items-center gap-2 rounded border border-amber-300 bg-amber-50 px-2 py-1.5 text-xs text-amber-800"
      data-testid="drawer-conflict">
      <span className="flex-1">{t('workbench.drawer.conflict', {
        fields: fields.map(f => t(`workbench.drawer.field.${f}` as 'workbench.drawer.field.cycle')).join(t('workbench.drafts.listSep')) })}</span>
      <button type="button" className="rounded border border-amber-400 bg-white px-2 py-1" onClick={() => resolve(true)}
        data-testid="drawer-conflict-new">{t('workbench.drawer.conflictUseNew')}</button>
      <button type="button" className="rounded border border-amber-400 bg-white px-2 py-1" onClick={() => resolve(false)}
        data-testid="drawer-conflict-mine">{t('workbench.drawer.conflictKeepMine')}</button>
    </div>
  )
}
