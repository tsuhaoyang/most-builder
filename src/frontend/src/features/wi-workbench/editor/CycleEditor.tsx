// 一列動作的格位編輯器（ADR-040 V4 交錯句型列＋格位視窗）：步驟 1 手填與右側抽屜（ADR-041 F3）共用。
// 受控元件：`cur`／`setCur` 由呼叫端持有；TMU 由後端單一引擎即時算（防抖 250 ms），經 `onTmu` 回報。
import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { Hint } from '../../../shared/ui/Hint'
import { useCalculate, useCreateCandidateVocab, type RuleSetOptions, type Vocab } from '../api'
import { aBandOpts, buildPayload, G_COLLECT_CODE, shortNarr, type ABand, type ASlot, type CycleState } from '../cycle'
import { ADistanceSelector } from './ADistanceSelector'
import { DsxA3Suggestion } from '../dsx/DsxA3Suggestion'
import { FlowRow, type SlotKey } from './FlowRow'

// ─── Sel: small native select (amber-bg) ───────────────────────────────────────
function Sel({ value, onChange, opts, cls }: {
  value: string; onChange: (v: string) => void
  opts: { v: string; l: string }[]; cls?: string
}) {
  return (
    <select
      className={cls ?? 'border-2 border-dashed border-slate-300 rounded px-1 py-0.5 text-sm bg-amber-50'}
      value={value} onChange={e => onChange(e.target.value)}
    >
      {opts.map(o => <option key={o.v} value={o.v}>{o.l}</option>)}
    </select>
  )
}

// ─── A-slot helpers ────────────────────────────────────────────────────────────
function aIdx(val: number, bands: ABand[]): number {
  if (val === 0) return 0
  for (const b of bands) {
    const bv = b.max_value == null ? 999 : b.max_value
    if (val === bv) return b.index
  }
  return 0
}

function aAbbrev(slot: ASlot, aBands: { reach: ABand[]; twist: ABand[]; foot: ABand[] }): string {
  const m = Math.max(
    aIdx(slot.reach, aBands.reach),
    aIdx(slot.twist, aBands.twist),
    aIdx(slot.foot, aBands.foot),
  )
  return m > 0 ? `A${m}` : '—'
}

function aIsFilled(slot: ASlot): boolean {
  return slot.reach > 0 || slot.twist > 0 || slot.foot > 0
}


export interface CycleEditorProps {
  cur: CycleState
  setCur: Dispatch<SetStateAction<CycleState>>
  opts: RuleSetOptions
  vocab: Vocab[]
  editable: boolean
  /** 每次後端算完（或算不出）回報：tmu＝null 表示目前的格位算不出來，`error` 是原因 */
  onTmu?: (tmu: number | null, tech: string, error?: unknown) => void
}

export function CycleEditor({ cur, setCur, opts, vocab, editable, onTmu }: CycleEditorProps) {
  const { t } = useTranslation()
  const calc = useCalculate()
  const createVocab = useCreateCandidateVocab()
  const [tmu, setTmu] = useState<number | null>(null)
  const [tech, setTech] = useState('')
  // ── [C] slot modal ─────────────────────────────────────────────────────────
  const [activeSlot, setActiveSlot] = useState<SlotKey | null>(null)
  const [showHandInMi, setShowHandInMi] = useState(true)
  function clearSlot(k: SlotKey) {
    switch (k) {
      case 'a0': set({ a0: { reach: 0, twist: 0, foot: 0 } }); break
      case 'b1': set({ b1: null }); break
      case 'g': set({ g: '', gMod: {}, gRepeat: 1 }); break
      case 'a3': set({ a3: { reach: 0, twist: 0, foot: 0 } }); break
      case 'b4': set({ b4: null }); break
      case 'p': set({ p_base: '', p_addons: [], precision: false, pRepeat: 1 }); break
      case 'm': set({ m: { verb: '', distance: 30, angle: 90, rev: 1, dia: 10 } }); break
      case 'x': set({ x: 'x_none', x_sec: 0, xRepeat: 1 }); break
      case 'i': set({ i: 'i_none' }); break
      case 'a6': set({ a6: { reach: 0, twist: 0, foot: 0 } }); break
    }
  }

  // 格位視窗：Esc 關閉
  useEffect(() => {
    if (!activeSlot) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.isComposing) setActiveSlot(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activeSlot])

  // ── debounced backend calculate ───────────────────────────────────────────
  const payload = useMemo(() => buildPayload(cur, opts.code), [cur, opts])
  useEffect(() => {
    let stale = false  // 格位又改了：前一次還在路上的試算不算數（防抖期間回來也不能當成新格位的 TMU）
    const id = setTimeout(() => calc.mutate(payload, {
      onSuccess: r => { if (stale) return; setTmu(r.total_tmu); setTech(r.tech_line); onTmu?.(r.total_tmu, r.tech_line) },
      onError: e => { if (stale) return; setTmu(null); setTech(''); onTmu?.(null, '', e) },
    }), 250)
    return () => { stale = true; clearTimeout(id) }
  }, [JSON.stringify(payload)]) // eslint-disable-line react-hooks/exhaustive-deps

  // ── helpers ───────────────────────────────────────────────────────────────
  const set = (patch: Partial<CycleState>) => setCur(c => ({ ...c, ...patch }))
  const gm = cur.seq === 'GM'
  const vname = (_kind: string, id: string) => vocab.find(v => v.id === id)?.name_zh ?? ''
  const label = (kind: string, code: string) => {
    const m: Record<string, { code: string; label: string }[]> = { g: opts.g, p_base: opts.p_bases, m_verb: opts.m_verbs }
    return m[kind]?.find(o => o.code === code)?.label ?? ''
  }

  // ── slot builder helpers (used in modal) ───────────────────────────────────
  // A 格（ADR-022 批次 C 的版式，2026-12-21 移回）：上＝工位伸手範圍圖＋對照表／實際距離；下＝手轉角度、腳步。
  // 系統算出的實際公分（不是檔位值）在下拉裡另列一項，不會被顯示成「無」
  const withMeasured = (o: { v: string; l: string }[], cur: number) =>
    cur > 0 && !o.some(x => parseFloat(x.v) === cur) ? [...o, { v: String(cur), l: t('workbench.aBand.measured', { value: cur }) }] : o
  // isReturn（A6 返回段）只有距離：返回格只計伸手，手轉、腳步非零引擎會報錯
  const aBlock = (slot: ASlot, onSlot: (s: ASlot) => void, isReturn = false) => (
    <div className="space-y-3">
      <div className="text-xs font-medium text-slate-600">{t('workbench.slot.a.reachDistance')}</div>
      <ADistanceSelector value={slot.reach} bands={opts.a_bands.reach} onChange={cm => onSlot({ ...slot, reach: cm })} />
      {isReturn && (slot.twist > 0 || slot.foot > 0) && (
        <p className="text-xs text-amber-700 flex items-center gap-2" data-testid="a-return-extra">
          {t('workbench.slot.a.returnExtra')}
          <button type="button" className="px-1.5 border rounded" onClick={() => onSlot({ ...slot, twist: 0, foot: 0 })}>
            {t('workbench.slot.a.returnExtraClear')}</button>
        </p>
      )}
      {!isReturn && (['twist', 'foot'] as const).map(comp => (
        <div key={comp} className="flex items-center gap-3">
          <label className="text-xs font-medium text-slate-600 min-w-[64px]">
            {comp === 'twist' ? t('workbench.slot.a.twist') : t('workbench.slot.a.foot')}
          </label>
          <Sel value={String(slot[comp] || 0)}
            opts={withMeasured(aBandOpts(opts.a_bands[comp], comp).map(o => ({ v: String(o.v), l: o.l })), slot[comp] || 0)}
            onChange={v => onSlot({ ...slot, [comp]: parseFloat(v) || 0 })} />
        </div>
      ))}
    </div>
  )
  const bBlock = (key: 'b1' | 'b4') => (
    <span className="inline-flex items-center align-middle">
      <Hint tip={t('workbench.slot.b.hint')} />
      <Sel value={cur[key] ?? ''} onChange={v => set({ [key]: v || null } as Partial<CycleState>)}
        opts={[{ v: '', l: t('workbench.slot.b.none') }, ...opts.b.filter(b => b.code !== 'b_none').map(b => ({ v: b.code, l: b.label }))]} />
    </span>
  )
  const gBlock = () => {
    const g = opts.g.find(x => x.code === cur.g)
    return (
      <span className="inline-flex flex-wrap items-center gap-1 align-middle">
        <Hint tip={t('workbench.slot.g.hint')} />
        <Sel value={cur.g} onChange={v => set({ g: v, gMod: {} })}
          opts={[{ v: '', l: t('workbench.wiEditor.gPick') }, ...opts.g.map(o => ({ v: o.code, l: o.label }))]} />
        {g?.requires_modifier && g.modifier_key && (
          <Sel value={cur.gMod[g.modifier_key] ? '1' : '0'}
            onChange={v => set({ gMod: { ...cur.gMod, [g.modifier_key!]: v === '1' } })}
            opts={[
              { v: '0', l: t('workbench.slot.g.modifierOff', { key: g.modifier_key }) },
              { v: '1', l: `✓ ${g.modifier_key}` },
            ]} />
        )}
        {cur.g === G_COLLECT_CODE && (  // 只提醒，不擋；與草稿列的 multi_pickup 提示同一句
          <span role="note" className="basis-full text-xs text-violet-700" data-testid="g-multi-pickup">{t('workbench.drafts.multiPickup')}</span>
        )}
      </span>
    )
  }
  const pBlock = () => (
    <span className="inline-flex flex-wrap items-center gap-1 align-middle">
      <Hint tip={t('workbench.slot.p.hint')} />
      <Sel value={cur.p_base} onChange={v => set({ p_base: v })}
        opts={[{ v: '', l: t('workbench.wiEditor.pPick') }, ...opts.p_bases.map(o => ({ v: o.code, l: o.label }))]} />
      {[0, 1].map(i => (
        <Sel key={i} value={cur.p_addons[i] ?? ''}
          onChange={v => { const a = cur.p_addons.filter((_, j) => j !== i); if (v) a.splice(i, 0, v); set({ p_addons: a.slice(0, 2) }) }}
          opts={[{ v: '', l: t('workbench.wiEditor.pAddon') }, ...opts.p_addons.map(o => ({ v: o.code, l: o.label }))]} />
      ))}
      {cur.p_addons.some(c => opts.p_addons.find(a => a.code === c)?.needs_precision) && (
        <Sel value={cur.precision ? '1' : '0'} onChange={v => set({ precision: v === '1' })}
          opts={[{ v: '0', l: t('workbench.slot.p.precisionOff') }, { v: '1', l: t('workbench.slot.p.precisionOn') }]} />
      )}
    </span>
  )
  // CM sub-blocks (used in modal for M/X/I separately)
  const mVerbBlock = () => {
    const mv = opts.m_verbs.find(x => x.code === cur.m.verb)
    const k = mv?.pricing_kind
    return (
      <span className="inline-flex flex-wrap items-center gap-1 align-middle">
        <Hint tip={t('workbench.slot.m.hint')} />
        <Sel value={cur.m.verb} onChange={v => set({ m: { ...cur.m, verb: v } })}
          opts={[{ v: '', l: t('workbench.slot.m.verbNone') }, ...opts.m_verbs.map(o => ({ v: o.code, l: o.label }))]} />
        {(k === 'ladder' || k === 'foot' || k === 'distance_ladder') && (
          <Sel value={String(cur.m.distance)} onChange={v => set({ m: { ...cur.m, distance: parseFloat(v) } })}
            opts={[...new Set([cur.m.distance, 4, 12, 18, 30, 45])].sort((a, b) => a - b).map(d => ({ v: String(d), l: t('workbench.slot.m.distance', { cm: d }) }))} />)}
        {(k === 'hand' || k === 'hand_twist') && (
          <Sel value={String(cur.m.angle)} onChange={v => set({ m: { ...cur.m, angle: parseFloat(v) } })}
            opts={[{ v: '90', l: t('workbench.slot.m.angle90') }, { v: '180', l: t('workbench.slot.m.angle180') }]} />)}
        {(k === 'rotate' || k === 'rotation_by_diameter') && (
          <Sel value={String(cur.m.rev)} onChange={v => set({ m: { ...cur.m, rev: parseInt(v) } })}
            opts={[1, 2, 3].map(r => ({ v: String(r), l: t('workbench.slot.m.revolutions', { count: r }) }))} />)}
      </span>
    )
  }
  const xBlock = () => {
    const xo = opts.x.find(o => o.code === cur.x)
    return (
      <span className="inline-flex flex-wrap items-center gap-1 align-middle">
        <Hint tip={t('workbench.slot.x.hint')} />
        <Sel value={cur.x} onChange={v => set({ x: v, xRepeat: 1 })} opts={opts.x.map(o => ({ v: o.code, l: o.label }))} />
        {xo?.mode === 'seconds' && (
          <input type="number" min={0} step={0.1}
            className="border-2 border-dashed border-slate-300 rounded w-20 px-1 text-sm bg-amber-50"
            value={cur.x_sec} onChange={e => set({ x_sec: parseFloat(e.target.value) || 0 })} placeholder={t('workbench.slot.x.secondsPlaceholder')} />
        )}
        {cur.x !== 'x_none' && (  // ADR-049：同一次拿住，動作重複幾次（A、B 格不可用；這裡只開放 X）
          <label className="inline-flex items-center gap-1 text-xs text-slate-600" title={t('workbench.slot.repeatHint')}>
            {t('workbench.slot.repeatCount')}
            <input type="number" min={1} max={99} step={1} data-testid="x-repeat" aria-label={t('workbench.slot.xRepeatAria')}
              className="border-2 border-dashed border-slate-300 rounded w-14 px-1 text-sm bg-amber-50"
              value={cur.xRepeat} onChange={e => set({ xRepeat: Math.min(99, Math.max(1, Math.trunc(Number(e.target.value)) || 1)) })} />
          </label>
        )}
      </span>
    )
  }
  const iBlock = () => (
    <span className="inline-flex items-center align-middle">
      <Hint tip={t('workbench.slot.i.hint')} />
      <Sel value={cur.i} onChange={v => set({ i: v })} opts={opts.i.map(o => ({ v: o.code, l: o.label }))} />
    </span>
  )

  // ── [C] slot block definitions ─────────────────────────────────────────────
  const gmSlots: Array<{ key: SlotKey; label: string; param: string; isFilled: boolean; abbrev: string }> = [
    {
      key: 'a0', label: t('workbench.wiEditor.slotLabel.aGet'), param: 'A',
      isFilled: aIsFilled(cur.a0),
      abbrev: aAbbrev(cur.a0, opts.a_bands),
    },
    {
      key: 'b1', label: 'B1', param: 'B',
      isFilled: !!cur.b1,
      abbrev: cur.b1 ? (opts.b.find(b => b.code === cur.b1)?.label.slice(0, 4) ?? 'B?') : '—',
    },
    {
      key: 'g', label: t('workbench.wiEditor.slotLabel.g'), param: 'G',
      isFilled: !!cur.g,
      abbrev: cur.g ? (opts.g.find(g => g.code === cur.g)?.label.slice(0, 4) ?? 'G?') : '—',
    },
    {
      key: 'a3', label: t('workbench.wiEditor.slotLabel.aPlace'), param: 'A',
      isFilled: aIsFilled(cur.a3),
      abbrev: aAbbrev(cur.a3, opts.a_bands),
    },
    {
      key: 'b4', label: 'B4', param: 'B',
      isFilled: !!cur.b4,
      abbrev: cur.b4 ? (opts.b.find(b => b.code === cur.b4)?.label.slice(0, 4) ?? 'B?') : '—',
    },
    {
      key: 'p', label: t('workbench.wiEditor.slotLabel.p'), param: 'P',
      isFilled: !!cur.p_base,
      abbrev: cur.p_base ? (opts.p_bases.find(p => p.code === cur.p_base)?.label.slice(0, 4) ?? 'P?') : '—',
    },
    {
      key: 'a6', label: t('workbench.wiEditor.slotLabel.aReturn'), param: 'A',
      isFilled: aIsFilled(cur.a6),
      abbrev: aAbbrev(cur.a6, opts.a_bands),
    },
  ]
  const cmSlots: Array<{ key: SlotKey; label: string; param: string; isFilled: boolean; abbrev: string }> = [
    {
      key: 'a0', label: t('workbench.wiEditor.slotLabel.aGet'), param: 'A',
      isFilled: aIsFilled(cur.a0),
      abbrev: aAbbrev(cur.a0, opts.a_bands),
    },
    {
      key: 'b1', label: 'B1', param: 'B',
      isFilled: !!cur.b1,
      abbrev: cur.b1 ? (opts.b.find(b => b.code === cur.b1)?.label.slice(0, 4) ?? 'B?') : '—',
    },
    {
      key: 'g', label: t('workbench.wiEditor.slotLabel.g'), param: 'G',
      isFilled: !!cur.g,
      abbrev: cur.g ? (opts.g.find(g => g.code === cur.g)?.label.slice(0, 4) ?? 'G?') : '—',
    },
    {
      key: 'm', label: t('workbench.wiEditor.slotLabel.m'), param: 'M',
      isFilled: !!cur.m.verb,
      abbrev: cur.m.verb ? (opts.m_verbs.find(m => m.code === cur.m.verb)?.label.slice(0, 4) ?? 'M?') : '—',
    },
    {
      key: 'x', label: t('workbench.wiEditor.slotLabel.x'), param: 'X',
      isFilled: cur.x !== 'x_none',
      abbrev: cur.x !== 'x_none' ? (opts.x.find(x => x.code === cur.x)?.label.slice(0, 4) ?? 'X?') : '—',
    },
    {
      key: 'i', label: t('workbench.wiEditor.slotLabel.i'), param: 'I',
      isFilled: cur.i !== 'i_none',
      abbrev: cur.i !== 'i_none' ? (opts.i.find(i => i.code === cur.i)?.label.slice(0, 4) ?? 'I?') : '—',
    },
    {
      key: 'a6', label: t('workbench.wiEditor.slotLabel.aReturn'), param: 'A',
      isFilled: aIsFilled(cur.a6),
      abbrev: aAbbrev(cur.a6, opts.a_bands),
    },
  ]
  const currentSlots = gm ? gmSlots : cmSlots

  // Modal label per slot
  // 格位 modal 抬頭共用 workbench.slot.modalTitle（原與已移除的 workbench-v3/SlotBuilder 共用）
  const slotModalLabel = (k: SlotKey) => t(`workbench.slot.modalTitle.${k}`)


  return (
    <>
    <FlowRow
      cur={cur}
      setCur={setCur}
      vocab={vocab}
      slots={currentSlots.map(sl => ({ key: sl.key, isFilled: sl.isFilled, abbrev: sl.abbrev }))}
      onOpenSlot={k => setActiveSlot(k)}
      onClearSlot={clearSlot}
      onCreateVocab={editable ? (kind, name, assign) => createVocab.mutate({ kind, name_zh: name },
        { onSuccess: v => assign(v.id) }) : undefined}
      showHandInMi={showHandInMi}
      onShowHandInMiChange={setShowHandInMi}
      tmu={tmu}
      tech={tech}
      miSentence={shortNarr(cur, label, vname, showHandInMi)}
    />
    {/* ═══ [C] Slot Modal ═══ */}
    {activeSlot && (
      <div
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
        data-slot-modal=""
        onClick={() => setActiveSlot(null)}
      >
        <div
          className={`bg-white rounded-xl border shadow-2xl p-5 ${activeSlot.startsWith('a') ? 'max-w-2xl' : 'max-w-lg'} w-full mx-4 space-y-4`}
          onClick={e => e.stopPropagation()}
        >
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-base">{slotModalLabel(activeSlot)}</h3>
            <button onClick={() => setActiveSlot(null)}
              className="text-slate-400 hover:text-slate-600 text-lg leading-none">✕</button>
          </div>
          <div className="py-1">
            {activeSlot === 'a0' && aBlock(cur.a0, s => set({ a0: s }))}
            {activeSlot === 'b1' && bBlock('b1')}
            {activeSlot === 'g' && gBlock()}
            {activeSlot === 'a3' && (
              <>
                {aBlock(cur.a3, s => set({ a3: s }))}
                {/* DSX 建議距離（MVP，契約草案 §1.1／§3.1 掛載點更正）：只在 a3（from→to
                    物件間移動）出現，不做 a0／a6（§0.2）。這個面板組的是尚未存檔的新列，
                    wi_row_id 選填不帶——D4：建議值，never 自動寫入，需使用者明確點選填入。
                    reach／foot 兩顆填入按鈕各自獨立（2026-08-24 拿掉互斥：MOST 引擎算
                    TMU 對 A 格取 max(reach_index, foot_index, twist_index)，同一格
                    reach_cm／foot_cm 本來就允許同時有值）。onFillReach/onFillFoot 仍用
                    setCur 的 functional updater 而非 `set` helper——`set` helper 的 patch
                    是呼叫當下用閉包裡的 cur.a3 算好的，若使用者快速連續操作、兩次 setCur
                    排進同一輪 React 更新，用 c => ({ ...c, a3: { ...c.a3, ... } }) 才能保證
                    讀到佇列裡最新的 a3、疊加而不是互相蓋掉。 */}
                <DsxA3Suggestion
                  fromVocabId={cur.nv.from}
                  toVocabId={cur.nv.to}
                  bandsReach={opts.a_bands.reach}
                  bandsFoot={opts.a_bands.foot}
                  onFillReach={cm => setCur(c => ({ ...c, a3: { ...c.a3, reach: cm } }))}
                  onFillFoot={cm => setCur(c => ({ ...c, a3: { ...c.a3, foot: cm } }))}
                />
              </>
            )}
            {activeSlot === 'b4' && bBlock('b4')}
            {activeSlot === 'p' && pBlock()}
            {activeSlot === 'm' && mVerbBlock()}
            {activeSlot === 'x' && xBlock()}
            {activeSlot === 'i' && iBlock()}
            {activeSlot === 'a6' && aBlock(cur.a6, s => set({ a6: s }), true)}
          </div>
          {/* Live TMU preview in modal */}
          <div className="text-xs text-slate-500 border-t pt-2">
            {t('workbench.slot.previewTmu')} <b className="text-sky-700">{tmu ?? t('workbench.slot.computing')}</b>
            {tech && <span className="ml-2 font-mono text-slate-400">{tech}</span>}
          </div>
          <div className="flex justify-end">
            <button onClick={() => setActiveSlot(null)}
              className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm">{t('workbench.slot.confirm')}</button>
          </div>
        </div>
      </div>
    )}
    </>
  )
}
