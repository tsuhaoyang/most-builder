// ADR-046：中間畫布（純 SVG）。group 方塊（拖標題移動）、atomic 紫色虛線框、沒有 group 的動作可拖；
// 從動作右邊的綠點拖到另一個動作＝建線；點線可刪；滾輪捲動、Ctrl＋滾輪縮放、拖空白處平移。
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Row } from '../wi-workbench/store'
import { usePrecedenceStore } from './precedenceStore'
import { CW, HH, PAD, RH, cardsOf, lineage, nodeBoxes, predsOf, succsOf, edgeKey } from './precedenceLogic'
import { SENT_COLORS } from './PrecedenceLeft'
import { sourceGroups } from './precedenceLogic'

export type Selection =
  | { type: 'node'; id: string }
  | { type: 'edge'; pred: string; row: string }
  | { type: 'group'; key: string }
  | null

interface Props {
  rows: Row[]
  narr: (r: Row) => string
  selection: Selection
  setSelection: (s: Selection) => void
  picked: Set<string>
  editable: boolean
  onConnect: (pred: string, row: string) => void
}

const trunc = (s: string, n: number): string => (s.length > n ? s.slice(0, n - 1) + '…' : s)
const noOf = (key: string): string => key.replace(/^\D+/, '')

type Op =
  | { type: 'move'; key: string; ox: number; oy: number; moved: boolean }
  | { type: 'pan'; x: number; y: number; vx: number; vy: number; moved: boolean }
  | { type: 'line'; from: string }

export function PrecedenceCanvas({ rows, narr, selection, setSelection, picked, editable, onConnect }: Props) {
  const { t } = useTranslation()
  const model = usePrecedenceStore(s => s.model)
  const layout = usePrecedenceStore(s => s.layout)
  const problem = usePrecedenceStore(s => s.cycle)
  const moveCard = usePrecedenceStore(s => s.moveCard)

  const order = useMemo(() => rows.map(r => r.id), [rows])
  const byId = useMemo(() => new Map(rows.map(r => [r.id, r])), [rows])
  const rowNo = useMemo(() => new Map(rows.map((r, i) => [r.id, i + 1])), [rows])
  const cards = useMemo(() => cardsOf(model, order), [model, order])
  const boxes = useMemo(() => nodeBoxes(model, cards, layout), [model, cards, layout])
  // 原話色條：與左欄同一組顏色
  const sentIdx = useMemo(() => {
    const m = new Map<string, number>()
    sourceGroups(rows).forEach((g, i) => g.ids.forEach(id => m.set(id, i)))
    return m
  }, [rows])

  const svgRef = useRef<SVGSVGElement | null>(null)
  const [view, setView] = useState({ x: 20, y: 20, k: 1 })
  const viewRef = useRef(view)
  viewRef.current = view
  const op = useRef<Op | null>(null)
  const snapped = useRef(false)
  const [dragLine, setDragLine] = useState<{ x: number; y: number } | null>(null)
  const [panning, setPanning] = useState(false)

  const toWorld = (ev: { clientX: number; clientY: number }) => {
    const r = svgRef.current!.getBoundingClientRect()
    const v = viewRef.current
    return { x: (ev.clientX - r.left - v.x) / v.k, y: (ev.clientY - r.top - v.y) / v.k }
  }

  // 滾輪要 preventDefault，React 的 onWheel 是 passive，所以直接掛原生事件
  useEffect(() => {
    const el = svgRef.current
    if (!el) return
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault()
      const v = viewRef.current
      if (!(ev.ctrlKey || ev.metaKey)) {
        setView({ ...v, x: v.x - (ev.shiftKey ? ev.deltaY : ev.deltaX), y: v.y - (ev.shiftKey ? 0 : ev.deltaY) })
        return
      }
      const r = el.getBoundingClientRect()
      const mx = ev.clientX - r.left; const my = ev.clientY - r.top
      const k2 = Math.min(2.5, Math.max(0.3, v.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12)))
      setView({ x: mx - (mx - v.x) * k2 / v.k, y: my - (my - v.y) * k2 / v.k, k: k2 })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [])

  useEffect(() => {
    const onMove = (ev: MouseEvent) => {
      const o = op.current
      if (!o) return
      if (o.type === 'line') { const w = toWorld(ev); setDragLine({ x: w.x, y: w.y }) }
      else if (o.type === 'move') {
        const w = toWorld(ev)
        o.moved = true
        moveCard(o.key, w.x - o.ox, w.y - o.oy, !snapped.current)
        snapped.current = true
      } else {
        if (Math.abs(ev.clientX - o.x) + Math.abs(ev.clientY - o.y) > 3) o.moved = true
        setView(v => ({ ...v, x: o.vx + ev.clientX - o.x, y: o.vy + ev.clientY - o.y }))
      }
    }
    const onUp = (ev: MouseEvent) => {
      const o = op.current
      op.current = null
      if (!o) return
      if (o.type === 'line') {
        setDragLine(null)
        const n = (ev.target as Element | null)?.closest?.('[data-node]')
        if (n) onConnect(o.from, (n as HTMLElement).dataset.node!)
      } else if (o.type === 'move') {
        if (!o.moved) {
          if (o.key.startsWith('row:')) setSelection({ type: 'node', id: o.key.slice(4) })
          else setSelection({ type: 'group', key: o.key })
        }
      } else {
        if (!o.moved) setSelection(null)
        setPanning(false)
      }
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => { window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onConnect, moveCard, setSelection])

  const onMouseDown = (ev: React.MouseEvent) => {
    const tg = ev.target as Element
    const h = tg.closest('[data-handle]') as HTMLElement | null
    if (h) { if (!editable) return; ev.stopPropagation(); op.current = { type: 'line', from: h.dataset.handle! }; return }
    const d = tg.closest('[data-drag]') as HTMLElement | null
    if (d) {
      const key = d.dataset.drag!
      const w = toWorld(ev)
      const p = layout[key] ?? { x: 0, y: 0 }
      snapped.current = false
      op.current = { type: 'move', key, ox: w.x - p.x, oy: w.y - p.y, moved: false }
      return
    }
    if (!tg.closest('[data-node],[data-edge]')) {
      op.current = { type: 'pan', x: ev.clientX, y: ev.clientY, vx: viewRef.current.x, vy: viewRef.current.y, moved: false }
      setPanning(true)
    }
  }

  const onClick = (ev: React.MouseEvent) => {
    const tg = ev.target as Element
    const e = tg.closest('[data-edge]') as HTMLElement | null
    if (e) { const [pred, row] = e.dataset.edge!.split('>'); setSelection({ type: 'edge', pred, row }); return }
    const n = tg.closest('[data-node]') as HTMLElement | null
    if (n && !n.hasAttribute('data-drag') && !tg.closest('[data-handle]')) setSelection({ type: 'node', id: n.dataset.node! })
  }

  // 選取動作時：前後動作高亮（直接＝深色，間接＝淺色）
  const selId = selection?.type === 'node' ? selection.id : null
  const near = useMemo(() => selId ? { pre: new Set(predsOf(model, selId)), post: new Set(succsOf(model, selId)), ...lineage(model, selId) } : null, [model, selId])
  const problemSet = useMemo(() => new Set(problem), [problem])

  const nameOf = (ids: string[]): string => {
    const f = byId.get(ids[0])
    return f?.wiGroup || f?.sourceText || ''
  }

  return (
    <div className={`relative h-full border rounded-lg bg-slate-50 overflow-hidden ${panning ? 'cursor-grabbing' : 'cursor-grab'}`} data-testid="prec-canvas">
      <svg ref={svgRef} className="w-full h-full block select-none" data-testid="prec-svg" onMouseDown={onMouseDown} onClick={onClick}>
        <defs>
          <marker id="prec-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#475569" /></marker>
          <marker id="prec-arr-sel" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#dc2626" /></marker>
          <marker id="prec-arr-hl" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#0f766e" /></marker>
        </defs>
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
          {cards.filter(c => c.gkey).map(c => {
            const p = layout[c.key] ?? { x: 0, y: 0 }
            const H = HH + c.ids.length * RH + PAD * 2
            const isSel = selection?.type === 'group' && selection.key === c.key
            const nm = nameOf(c.ids)
            const runs: Record<string, number[]> = {}
            c.ids.forEach((id, k) => { const a = model.atomicOf[id]; if (a) (runs[a] = runs[a] || []).push(k) })
            return (
              <g key={c.key} data-testid={`group-${c.key}`}>
                <rect x={p.x} y={p.y} width={CW} height={H} rx={8} fill="#f0f9ff" stroke={isSel ? '#0369a1' : '#7dd3fc'} strokeWidth={isSel ? 2.5 : 1.5} />
                <g data-drag={c.key} data-testid={`group-title-${c.key}`} style={{ cursor: 'move' }}>
                  <rect x={p.x} y={p.y} width={CW} height={HH} rx={8} fill="#bae6fd" />
                  <text x={p.x + 10} y={p.y + 17} fontSize={12} fontWeight={700} fill="#075985">
                    {t('levelSystem.prec.canvas.groupTitle', { n: noOf(c.key) })}{nm ? ' ' + trunc(nm, 10) : ''}
                  </text>
                </g>
                {Object.entries(runs).map(([a, ks]) => {
                  const y0 = p.y + HH + PAD + Math.min(...ks) * RH - 2
                  const y1 = p.y + HH + PAD + (Math.max(...ks) + 1) * RH + 2
                  return (
                    <g key={a} data-testid={`atomic-${a}`}>
                      <rect x={p.x + 3} y={y0} width={CW - 6} height={y1 - y0} rx={6} fill="#faf5ff" stroke="#a855f7" strokeDasharray="5 3" strokeWidth={1.5} />
                      <text transform={`translate(${p.x + 13},${(y0 + y1) / 2}) rotate(-90)`} textAnchor="middle" fontSize={10} fill="#7e22ce" fontWeight={700}>
                        {t('levelSystem.prec.canvas.atomicLabel', { n: noOf(a) })}
                      </text>
                    </g>
                  )
                })}
              </g>
            )
          })}

          {model.edges.map(e => {
            const A = boxes.get(e.pred); const B = boxes.get(e.row)
            if (!A || !B) return null
            const x1 = A.x + A.w; const y1 = A.y + A.h / 2; const x2 = B.x; const y2 = B.y + B.h / 2
            const dx = Math.max(40, Math.abs(x2 - x1) / 2)
            const d = `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2 - 2},${y2}`
            const k = edgeKey(e)
            const s = selection?.type === 'edge' && selection.pred === e.pred && selection.row === e.row
            const adj = !!selId && (e.pred === selId || e.row === selId)
            const col = s ? '#dc2626' : adj ? '#0f766e' : '#475569'
            return (
              <g key={k}>
                <path d={d} fill="none" stroke={col} strokeWidth={s || adj ? 2.5 : 1.6} markerEnd={`url(#${s ? 'prec-arr-sel' : adj ? 'prec-arr-hl' : 'prec-arr'})`} />
                <path d={d} fill="none" stroke="transparent" strokeWidth={12} style={{ cursor: 'pointer' }} data-edge={k} data-testid={`edge-${k}`} />
              </g>
            )
          })}

          {[...boxes].map(([id, q]) => {
            const r = byId.get(id)
            if (!r) return null
            const color = SENT_COLORS[(sentIdx.get(id) ?? 0) % SENT_COLORS.length]
            const isSel = selId === id; const isPick = picked.has(id)
            const bad = problemSet.has(id)
            const direct = !!near && (near.pre.has(id) || near.post.has(id))
            const indirect = !!near && !direct && (near.before.has(id) || near.after.has(id))
            const fill = isSel ? '#fef9c3' : direct ? (near!.pre.has(id) ? '#dbeafe' : '#ffedd5') : indirect ? '#f1f5f9' : isPick ? '#ecfeff' : '#fff'
            const stroke = bad ? '#dc2626' : isSel ? '#ca8a04' : isPick ? '#06b6d4' : direct ? '#64748b' : '#cbd5e1'
            const text = narr(r)
            return (
              <g key={id} data-node={id} data-testid={`node-${id}`} {...(q.loose ? { 'data-drag': `row:${id}` } : {})} style={{ cursor: 'pointer' }}>
                <rect x={q.x} y={q.y} width={q.w} height={q.h} rx={5} fill={fill} stroke={stroke} strokeWidth={bad || isSel || isPick ? 2.5 : 1} />
                <rect x={q.x} y={q.y} width={4} height={q.h} rx={2} fill={color} />
                <text x={q.x + 9} y={q.y + 14} fontSize={11.5} fontWeight={600}>#{rowNo.get(id)} {trunc(text, 27)}</text>
                <text x={q.x + 9} y={q.y + q.h - 5} fontSize={10} fill="#64748b">{trunc(t('levelSystem.prec.canvas.original') + (r.sourceText || r.wiGroup || ''), 34)}</text>
                <title>{`#${rowNo.get(id)} ${text}\n${t('levelSystem.prec.canvas.original')}${r.sourceText ?? ''}`}</title>
                {editable && (
                  <circle data-handle={id} data-testid={`handle-${id}`} cx={q.x + q.w} cy={q.y + q.h / 2} r={6} fill="#0f766e" stroke="#fff" strokeWidth={2} style={{ cursor: 'crosshair' }}>
                    <title>{t('levelSystem.prec.canvas.handle')}</title>
                  </circle>
                )}
              </g>
            )
          })}

          {dragLine && op.current?.type === 'line' && (() => {
            const q = boxes.get(op.current.from)
            if (!q) return null
            const x1 = q.x + q.w; const y1 = q.y + q.h / 2
            return <path d={`M${x1},${y1} C${x1 + 50},${y1} ${dragLine.x - 50},${dragLine.y} ${dragLine.x},${dragLine.y}`} fill="none" stroke="#0f766e" strokeWidth={2} strokeDasharray="4 3" markerEnd="url(#prec-arr)" style={{ pointerEvents: 'none' }} />
          })()}
        </g>
      </svg>
    </div>
  )
}
