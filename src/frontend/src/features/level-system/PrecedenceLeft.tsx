// ADR-046：左欄。動作清單依原話分組（可收合）、勾選（Shift 連選），上面是建／移出 group 與 atomic group 的按鈕。
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Row } from '../wi-workbench/store'
import { rangeBetween, sourceGroups, type PModel } from './precedenceLogic'

export const SENT_COLORS = ['#0ea5e9', '#f97316', '#a855f7', '#22c55e', '#ef4444', '#eab308', '#14b8a6', '#ec4899', '#6366f1', '#84cc16', '#78716c', '#06b6d4']
const noOf = (key: string): string => key.replace(/^\D+/, '')

interface Props {
  rows: Row[]
  narr: (r: Row) => string
  model: PModel
  picked: Set<string>
  setPicked: (s: Set<string>) => void
  editable: boolean
  onMakeGroup: () => void
  onMakeAtomic: () => void
  onRemoveGroup: () => void
  onRemoveAtomic: () => void
}

export function PrecedenceLeft({ rows, narr, model, picked, setPicked, editable, onMakeGroup, onMakeAtomic, onRemoveGroup, onRemoveAtomic }: Props) {
  const { t } = useTranslation()
  const groups = useMemo(() => sourceGroups(rows), [rows])
  const flat = useMemo(() => groups.flatMap(g => g.ids), [groups])
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [last, setLast] = useState<string | null>(null)
  const rowNo = useMemo(() => new Map(rows.map((r, i) => [r.id, i + 1])), [rows])
  const byId = useMemo(() => new Map(rows.map(r => [r.id, r])), [rows])

  const click = (id: string, shift: boolean) => {
    if (!editable) return
    const next = new Set(picked)
    if (shift && last) rangeBetween(flat, last, id).forEach(x => next.add(x))
    else { if (next.has(id)) next.delete(id); else next.add(id); setLast(id) }
    setPicked(next)
  }

  return (
    <div className="flex flex-col min-h-0 h-full border rounded-lg bg-white" data-testid="prec-left">
      {editable && (
        <div className="p-2 border-b space-y-1">
          <div className="text-xs text-slate-500">
            {t('levelSystem.prec.left.selected', { count: picked.size })}{' '}
            <button type="button" className="underline text-sky-700" onClick={() => setPicked(new Set())}>{t('levelSystem.prec.left.clear')}</button>{' '}
            <span>{t('levelSystem.prec.left.shiftHint')}</span>
          </div>
          <div className="flex flex-wrap gap-1">
            <button type="button" data-testid="prec-mk-group" title={t('levelSystem.prec.left.mkGTitle')} onClick={onMakeGroup}
              className="px-2 py-0.5 rounded border text-xs bg-sky-700 text-white border-sky-700">{t('levelSystem.prec.left.mkG')}</button>
            <button type="button" data-testid="prec-mk-atomic" title={t('levelSystem.prec.left.mkATitle')} onClick={onMakeAtomic}
              className="px-2 py-0.5 rounded border text-xs bg-purple-700 text-white border-purple-700">{t('levelSystem.prec.left.mkA')}</button>
            <button type="button" data-testid="prec-rm-group" title={t('levelSystem.prec.left.rmGTitle')} onClick={onRemoveGroup}
              className="px-2 py-0.5 rounded border text-xs bg-white">{t('levelSystem.prec.left.rmG')}</button>
            <button type="button" data-testid="prec-rm-atomic" onClick={onRemoveAtomic}
              className="px-2 py-0.5 rounded border text-xs bg-white">{t('levelSystem.prec.left.rmA')}</button>
          </div>
        </div>
      )}
      <div className="flex-1 overflow-auto p-2 text-xs" data-testid="prec-list">
        {groups.map((g, gi) => {
          const open = !collapsed.has(g.key)
          const color = SENT_COLORS[gi % SENT_COLORS.length]
          return (
            <div key={g.key} className="mb-1.5" data-testid="prec-sent">
              <button type="button" className="w-full text-left font-semibold py-0.5" aria-expanded={open}
                onClick={() => setCollapsed(c => { const n = new Set(c); if (n.has(g.key)) n.delete(g.key); else n.add(g.key); return n })}>
                <span style={{ color }}>■</span> {open ? '▾' : '▸'} {g.title ?? t('levelSystem.prec.left.noSource')}{' '}
                <small className="font-normal text-slate-500">{t('levelSystem.prec.left.sourceCount', { count: g.ids.length })}</small>
              </button>
              {open && g.ids.map(id => {
                const r = byId.get(id)!
                const gk = model.groupOf[id]; const ak = model.atomicOf[id]
                return (
                  <div key={id} data-testid={`prec-row-${id}`} onClick={e => click(id, e.shiftKey)}
                    className={`flex gap-1.5 items-start pl-3 py-0.5 select-none ${editable ? 'cursor-pointer hover:bg-slate-50' : ''}`}>
                    <input type="checkbox" tabIndex={-1} checked={picked.has(id)} readOnly disabled={!editable} className="mt-0.5" />
                    <span>
                      <span className="text-slate-400">#{rowNo.get(id)}</span> {narr(r)}
                      {gk && <span className="ml-1 px-1 rounded-full bg-sky-100 text-sky-800 text-[11px]" data-testid="tag-g">G{noOf(gk)}</span>}
                      {ak && <span className="ml-1 px-1 rounded-full bg-purple-100 text-purple-800 text-[11px]" data-testid="tag-a">A{noOf(ak)}</span>}
                    </span>
                  </div>
                )
              })}
            </div>
          )
        })}
      </div>
    </div>
  )
}
