// 兩個抽屜共用的編輯狀態：只記「使用者改過的欄位」，沒改的一律跟著列的最新內容（重算、存檔後退回、別處的修改）。
// 同一欄兩邊都改了就列為衝突，由使用者選要留哪一個；選回目前值＝沒改。
import { useCallback, useEffect, useMemo, useState, type SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { zeroDistance, type CycleState } from '../cycle'

export type DistanceChoice = '' | 'manual' | 'not_applicable' | 'confirmed'
export interface RowForm { id: string; cur: CycleState; wiGroup: string; distance: DistanceChoice }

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
const A_KEYS = ['a0', 'a3', 'a6'] as const
/** 用 `from` 的距離蓋掉 `to` 的；M 換了動作就不蓋。`onlyZero`：只蓋目前是 0 的。 */
function withDistances(to: CycleState, from: CycleState, onlyZero = false): CycleState {
  const out = { ...to }
  for (const k of A_KEYS) {
    if (!onlyZero || (!to[k].reach && !to[k].foot)) out[k] = { ...to[k], reach: from[k].reach, foot: from[k].foot }
  }
  if (to.m.verb === from.m.verb && (!onlyZero || !to.m.distance)) out.m = { ...to.m, distance: from.m.distance }
  return out
}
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

/** `saved`：標了「無距離」、還沒存就改標「手動」時，清成 0 之前的內容；null＝沒有。 */
interface State { base: RowForm; mine: RowForm; conflicts: string[]; saved: CycleState | null }
/** 兩邊又相同的欄位不再是衝突。 */
const settled = (s: State): State => {
  const [m, b] = [flat(s.mine), flat(s.base)]
  return { ...s, conflicts: s.conflicts.filter(k => !same(m[k], b[k])) }
}

export function useRowForm(latest: RowForm | null) {
  const [s, setS] = useState<State | null>(null)
  const latestKey = latest ? JSON.stringify([latest.id, flat(latest)]) : ''
  // 送出期間可能已經換到別列：不是目前這一列就不管
  const load = useCallback((f: RowForm) => setS(p => (p?.mine.id === f.id ? { base: f, mine: f, conflicts: [], saved: null } : p)), [])
  useEffect(() => {
    if (!latest) return
    setS(p => {
      if (!p || p.base.id !== latest.id) return { base: latest, mine: latest, conflicts: [], saved: null }
      if (same(flat(p.base), flat(latest))) return p
      const r = rebase(p.base, p.mine, latest)
      return settled({ ...p, base: latest, mine: r.form, conflicts: [...new Set([...p.conflicts, ...r.conflicts])] })
    })
  }, [latestKey])  // eslint-disable-line react-hooks/exhaustive-deps
  const ready = !!s && s.mine.id === latest?.id
  return {
    form: ready ? shown(s.mine) : null,
    /** 沒有清成 0 的內容：標「無距離」的草稿送這個，由後端清並記下原值 */
    raw: ready ? s.mine.cur : null,
    /** 畫面上被清成 0 之前的內容 */
    hidden: !ready ? null : s.mine.distance === 'not_applicable' ? s.mine.cur : s.saved,
    /** 標了「無距離」還沒存就改標「手動」：目前的 0 是人看著認可的 */
    distancesSeen: ready && s.saved != null,
    dirty: ready && !same(flat(s.mine), flat(s.base)),
    distanceChanged: ready && s.mine.distance !== s.base.distance,
    conflicts: ready ? s.conflicts : [],
    load,
    setCur: useCallback((a: SetStateAction<CycleState>) =>
      setS(p => {
        if (!p) return p
        const next = typeof a === 'function' ? a(shown(p.mine).cur) : a
        return settled({ ...p, mine: { ...p.mine, cur: p.mine.distance === 'not_applicable' ? withDistances(next, p.mine.cur) : next } })
      }), []),
    edit: (v: Partial<Pick<RowForm, 'wiGroup' | 'distance'>>) => setS(p => {
      if (!p) return p
      const next = { ...p.mine, ...v }
      const [was, now] = [p.mine.distance, next.distance]
      // 改「手動」＝保留畫面上的 0；改成其他的＝沒標過，回到原本的值
      if (was === 'not_applicable' && now === 'manual') return settled({ ...p, saved: p.mine.cur, mine: { ...next, cur: zeroDistance(next.cur) } })
      if (p.saved && now !== 'manual') return settled({ ...p, saved: null, mine: { ...next, cur: withDistances(next.cur, p.saved, true) } })
      return settled({ ...p, mine: next })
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
