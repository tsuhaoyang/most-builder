// ADR-046：右欄。選動作＝原話／動作／所屬 G·A／「做完後才能做」／「要先做完」勾選清單／這個動作的設定；選線＝刪除；選 group＝名稱與解散。
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Row } from '../wi-workbench/store'
import { usePrecedenceStore } from './precedenceStore'
import { dissolveGroup, membersOf, type AtomicQtyIssue, predsOf, reach, removeEdge, succsOf, type PModel } from './precedenceLogic'
import type { Selection } from './PrecedenceCanvas'
import type { LbReport } from './api'
import { RowAttrs } from './RowAttrs'
import { qtyText } from './qtyText'

const noOf = (key: string): string => key.replace(/^\D+/, '')
const trunc = (s: string, n: number): string => (s.length > n ? s.slice(0, n - 1) + '…' : s)

interface Props {
  rows: Row[]
  narr: (r: Row) => string
  model: PModel
  selection: Selection
  setSelection: (s: Selection) => void
  editable: boolean
  report: LbReport | null
  onAddEdge: (pred: string, row: string) => void
  onEdit: (fn: (m: PModel) => PModel) => void
  help: string
  qtyIssues?: AtomicQtyIssue[]
}

export function PrecedencePanel({ rows, narr, model, selection, setSelection, editable, report, onAddEdge, onEdit, help, qtyIssues = [] }: Props) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState('')
  const order = useMemo(() => rows.map(r => r.id), [rows])
  const byId = useMemo(() => new Map(rows.map(r => [r.id, r])), [rows])
  const rowNo = useMemo(() => new Map(rows.map((r, i) => [r.id, i + 1])), [rows])
  const label = (id: string): string => `#${rowNo.get(id)} ${trunc(narr(byId.get(id)!), 32)}`
  const setProblem = usePrecedenceStore(s => s.setCycle)
  const qtyOf = (i: AtomicQtyIssue): string => qtyText(t, i, rowNo)

  if (!selection) {
    return (
      <div data-testid="prec-help">
        <h3 className="text-sm font-semibold mb-1">{t('levelSystem.prec.view.graph')}</h3>
        <div className="text-xs bg-teal-50 border border-teal-200 rounded p-2 leading-relaxed">{help}</div>
      </div>
    )
  }

  if (selection.type === 'edge') {
    const { pred, row } = selection
    if (!byId.has(pred) || !byId.has(row)) return null
    return (
      <div data-testid="prec-edge-panel">
        <h3 className="text-sm font-semibold mb-1">{t('levelSystem.prec.panel.edge')}</h3>
        <p className="text-sm">{label(pred)}<br /><b>{t('levelSystem.prec.panel.edgeText')}</b><br />{label(row)}</p>
        {editable && (
          <button type="button" data-testid="prec-edge-delete" className="mt-2 px-2 py-1 rounded border text-xs text-red-700"
            onClick={() => { onEdit(m => removeEdge(m, pred, row)); setSelection(null) }}>
            {t('levelSystem.prec.panel.edgeDelete')}
          </button>
        )}
      </div>
    )
  }

  if (selection.type === 'group') {
    const ms = membersOf(model, order, selection.key)
    if (!ms.length) return null
    const first = byId.get(ms[0])
    return (
      <div data-testid="prec-group-panel">
        <h3 className="text-sm font-semibold mb-1">{t('levelSystem.prec.canvas.groupTitle', { n: noOf(selection.key) })}</h3>
        <div className="text-[11px] text-slate-500">{t('levelSystem.prec.panel.groupName')}（{t('levelSystem.prec.panel.groupNameNote')}）</div>
        <div className="text-sm mb-2">{first?.wiGroup || first?.sourceText || '—'}</div>
        <div className="text-xs font-semibold">{t('levelSystem.prec.panel.groupMembers', { count: ms.length })}</div>
        {ms.map(id => (
          <div key={id} className="text-xs">{label(id)}{model.atomicOf[id] && <span className="ml-1 px-1 rounded-full bg-purple-100 text-purple-800">A{noOf(model.atomicOf[id])}</span>}</div>
        ))}
        {qtyIssues.filter(i => ms.some(m => model.atomicOf[m] === i.atomic)).map(i => (
          <div key={i.atomic} data-testid="panel-qty-warn" className="mt-2 text-[11px] bg-amber-50 border border-amber-200 rounded p-1.5 text-amber-900">⚠ {qtyOf(i)}</div>
        ))}
        {editable && (
          <>
            <button type="button" data-testid="prec-group-dissolve" className="mt-2 px-2 py-1 rounded border text-xs text-red-700"
              onClick={() => { onEdit(m => dissolveGroup(m, selection.key)); setSelection(null) }}>
              {t('levelSystem.prec.panel.dissolve')}
            </button>
            <p className="text-[11px] text-slate-500 mt-1">{t('levelSystem.prec.panel.dissolveNote')}</p>
          </>
        )}
      </div>
    )
  }

  // 動作
  const id = selection.id
  const r = byId.get(id)
  if (!r) return null
  const preds = new Set(predsOf(model, id))
  const succs = succsOf(model, id)
  const f = filter.trim().toLowerCase()
  const cand = rows.filter(x => x.id !== id && (!f || `#${rowNo.get(x.id)} ${narr(x)} ${x.sourceText ?? ''}`.toLowerCase().includes(f)))
    .sort((a, b) => (Number(preds.has(b.id)) - Number(preds.has(a.id))) || (rowNo.get(a.id)! - rowNo.get(b.id)!))
  const gk = model.groupOf[id]; const ak = model.atomicOf[id]

  return (
    <div data-testid="prec-node-panel" className="space-y-2">
      <div>
        <div className="text-[11px] text-slate-500">{t('levelSystem.prec.panel.source')}</div>
        <div className="border-l-4 border-sky-400 pl-2 text-sm" data-testid="panel-source">{r.sourceText || r.wiGroup || '—'}</div>
      </div>
      <div>
        <div className="text-[11px] text-slate-500">{t('levelSystem.prec.panel.action')}</div>
        <div className="text-sm"><b>#{rowNo.get(id)}</b> {narr(r)}</div>
        <div className="mt-1 text-xs">
          {gk ? <span className="px-1.5 rounded-full bg-sky-100 text-sky-800">{t('levelSystem.prec.panel.group', { n: noOf(gk) })}</span>
            : <span className="text-slate-500">{t('levelSystem.prec.panel.noGroup')}</span>}
          {ak && <span className="ml-1 px-1.5 rounded-full bg-purple-100 text-purple-800">{t('levelSystem.prec.panel.atomic', { n: noOf(ak) })}</span>}
        </div>
      </div>
      {qtyIssues.filter(i => i.atomic === ak).map(i => (
        <div key={i.atomic} data-testid="panel-qty-warn" className="text-[11px] bg-amber-50 border border-amber-200 rounded p-1.5 text-amber-900">⚠ {qtyOf(i)}</div>
      ))}
      <div data-testid="panel-dir-help" className="text-[11px] bg-slate-50 border border-slate-200 rounded p-1.5 space-y-1">
        <div className="font-semibold text-slate-600">{t('levelSystem.prec.panel.dirTitle')}</div>
        <svg width="150" height="26" viewBox="0 0 150 26" aria-hidden>
          <rect x="1" y="3" width="44" height="20" rx="4" fill="#dbeafe" stroke="#64748b" /><text x="23" y="17" fontSize="11" textAnchor="middle">#2</text>
          <path d="M46,13 L100,13" stroke="#475569" strokeWidth="1.6" markerEnd="url(#dir-arr)" />
          <defs><marker id="dir-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0L10,5L0,10z" fill="#475569" /></marker></defs>
          <rect x="102" y="3" width="44" height="20" rx="4" fill="#ffedd5" stroke="#64748b" /><text x="124" y="17" fontSize="11" textAnchor="middle">#3</text>
        </svg>
        <div>{t('levelSystem.prec.panel.dirExample')}</div>
        <div className="text-slate-500">{t('levelSystem.prec.panel.dirPreds')}</div>
        <div className="text-slate-500">{t('levelSystem.prec.panel.dirSuccs')}</div>
      </div>
      <div>
        <h4 className="text-xs font-semibold">{t('levelSystem.prec.panel.succs', { count: succs.length })}</h4>
        <div data-testid="panel-succs">
          {succs.length ? succs.map(x => (
            <button key={x} type="button" className="inline-block px-1.5 rounded-full bg-slate-100 text-xs m-0.5" onClick={() => setSelection({ type: 'node', id: x })}>#{rowNo.get(x)}</button>
          )) : <span className="text-xs text-slate-500">{t('levelSystem.prec.panel.none')}</span>}
        </div>
      </div>
      <div>
        <h4 className="text-xs font-semibold">{t('levelSystem.prec.panel.preds', { count: preds.size })}</h4>
        <input data-testid="panel-filter" className="w-full border rounded px-1.5 py-0.5 text-xs mb-1" placeholder={t('levelSystem.prec.panel.search')}
          value={filter} onChange={e => setFilter(e.target.value)} />
        <div className="max-h-64 overflow-auto" data-testid="panel-preds">
          {cand.map(x => {
            const checked = preds.has(x.id)
            const cyc = !checked && reach(model, id, x.id)
            return (
              <label key={x.id} data-testid={`pred-${x.id}`} className={`flex gap-1.5 items-start py-0.5 text-xs ${cyc ? 'text-slate-400' : ''}`}
                title={cyc ? t('levelSystem.prec.panel.cycleWhy', { row: label(x.id), id: label(id) }) : undefined}>
                <input type="checkbox" checked={checked} disabled={!editable || cyc} className="mt-0.5"
                  onChange={e => {
                    setProblem([])
                    if (e.target.checked) onAddEdge(x.id, id); else onEdit(m => removeEdge(m, x.id, id))
                  }} />
                <span><b>#{rowNo.get(x.id)}</b> {trunc(narr(x), 32)}<br /><span className="text-slate-500">{trunc(x.sourceText || x.wiGroup || '', 34)}</span>
                  {cyc && <span data-testid={`pred-why-${x.id}`} className="block text-[11px] text-amber-700">{t('levelSystem.prec.panel.cycleWhy', { row: label(x.id), id: label(id) })}</span>}
                </span>
              </label>
            )
          })}
        </div>
      </div>
      <RowAttrs id={id} report={report} editable={editable} />
    </div>
  )
}
