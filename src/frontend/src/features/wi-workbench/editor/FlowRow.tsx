// 交錯句型列＋摘要列（ADR-040 V4：手填改回舊「MOST 工作台」的版面，v3 SequenceSlotBuilder 對等）。
//
// GM＝使用手｜從哪裡｜A1｜B1｜G｜目標物｜元件｜A2｜B2｜P｜到哪裡｜A3；
// CM＝使用手｜從哪裡｜A1｜B1｜G｜目標物｜元件｜M｜到哪裡｜X｜I｜A3。
// （Howard 2026-12-11：CM 只要「從哪裡／到哪裡」兩個位置；X、I 發生在「到哪裡」，舊版另一欄「哪裡」拿掉）
// 格位內容由呼叫端（WiWorkbench）的格位視窗編輯（含 DSX 建議距離），這裡只負責排版、詞彙選擇與摘要。
// 前端不算 TMU：tmu／tech 由後端 calculate 傳入；小計＝單次×次數只是顯示用乘法，SIMO 為 0。
import { useMemo, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { PickerDialog, type PickerOption } from '../../../shared/ui/PickerDialog'
import { TMU_SEC } from '../../../shared/config'
import { migrateSeqState, type CycleState } from '../cycle'
import type { Vocab } from '../api'
import { FIELD_KINDS, type VocabKind } from '../../../shared/vocab/kinds'
import { subtotalTmu } from '../frequency'
import { FrequencyInput } from './FrequencyInput'

export type SlotKey = 'a0' | 'b1' | 'g' | 'a3' | 'b4' | 'p' | 'm' | 'x' | 'i' | 'a6'
type NvKey = 'obj' | 'from' | 'to' | 'component' | 'where'

export interface SlotView { key: SlotKey; isFilled: boolean; abbrev: string }

const HAND_CODES = ['RH', 'LH', 'BH'] as const
const handKey = (code: string) => `workbench.hand.${HAND_CODES.find(h => h === code) ?? 'none'}` as const
const EMPTY: PickerOption[] = []

// kinds：這一格可選的物件類別（第一個是「＋ 新增」時的類別；ADR-043 D2）
interface ContextItem { type: 'context'; key: string; labelKey: string; nvKey: NvKey; fieldKey: keyof typeof FIELD_KINDS; kinds: readonly VocabKind[] }
interface SlotItem { type: 'slot'; key: string; slotKey: SlotKey; param: string; captionKey: string }
type Item = { type: 'hand'; key: 'hand' } | ContextItem | SlotItem

const GM_ITEMS: Item[] = [
  { type: 'hand', key: 'hand' },
  { type: 'context', key: 'from', labelKey: 'from', nvKey: 'from', fieldKey: 'from', kinds: FIELD_KINDS.from },
  { type: 'slot', key: 'A1', slotKey: 'a0', param: 'A', captionKey: 'aGrasp' },
  { type: 'slot', key: 'B1', slotKey: 'b1', param: 'B', captionKey: 'bGrasp' },
  { type: 'slot', key: 'G', slotKey: 'g', param: 'G', captionKey: 'g' },
  { type: 'context', key: 'target', labelKey: 'target', nvKey: 'obj', fieldKey: 'target', kinds: FIELD_KINDS.target },
  { type: 'context', key: 'component', labelKey: 'component', nvKey: 'component', fieldKey: 'component', kinds: FIELD_KINDS.component },
  { type: 'slot', key: 'A2', slotKey: 'a3', param: 'A', captionKey: 'aMove' },
  { type: 'slot', key: 'B2', slotKey: 'b4', param: 'B', captionKey: 'bMove' },
  { type: 'slot', key: 'P', slotKey: 'p', param: 'P', captionKey: 'p' },
  { type: 'context', key: 'to', labelKey: 'to', nvKey: 'to', fieldKey: 'to', kinds: FIELD_KINDS.to },
  { type: 'slot', key: 'A3', slotKey: 'a6', param: 'A', captionKey: 'aReturn' },
]

const CM_ITEMS: Item[] = [
  { type: 'hand', key: 'hand' },
  { type: 'context', key: 'from', labelKey: 'from', nvKey: 'from', fieldKey: 'from', kinds: FIELD_KINDS.from },
  { type: 'slot', key: 'A1', slotKey: 'a0', param: 'A', captionKey: 'aGrasp' },
  { type: 'slot', key: 'B1', slotKey: 'b1', param: 'B', captionKey: 'bGrasp' },
  { type: 'slot', key: 'G', slotKey: 'g', param: 'G', captionKey: 'g' },
  { type: 'context', key: 'target', labelKey: 'target', nvKey: 'obj', fieldKey: 'target', kinds: FIELD_KINDS.target },
  { type: 'context', key: 'component', labelKey: 'component', nvKey: 'component', fieldKey: 'component', kinds: FIELD_KINDS.component },
  { type: 'slot', key: 'M', slotKey: 'm', param: 'M', captionKey: 'm' },
  { type: 'context', key: 'to', labelKey: 'to', nvKey: 'to', fieldKey: 'to', kinds: FIELD_KINDS.to },
  { type: 'slot', key: 'X', slotKey: 'x', param: 'X', captionKey: 'x' },
  { type: 'slot', key: 'I', slotKey: 'i', param: 'I', captionKey: 'i' },
  { type: 'slot', key: 'A3', slotKey: 'a6', param: 'A', captionKey: 'aReturn' },
]

// 色帶配色（v3 SlotBlock 對等）
const SLOT_COLORS: Record<string, { strip: string; filled: string; empty: string }> = {
  A: { strip: 'bg-[#4a9fd5] text-white', filled: 'bg-[#e8f4fd] text-[#2c6b9e] border-[#4a9fd5]', empty: 'bg-[#e8f4fd] text-[#2c6b9e] border-[#4a9fd5] border-dashed' },
  B: { strip: 'bg-[#999999] text-white', filled: 'bg-[#f0f0f0] text-[#555555] border-[#999999]', empty: 'bg-[#f0f0f0] text-[#555555] border-[#999999] border-dashed' },
  G: { strip: 'bg-[#4aaf4a] text-white', filled: 'bg-[#e8fbe8] text-[#2d7a2d] border-[#4aaf4a]', empty: 'bg-[#e8fbe8] text-[#2d7a2d] border-[#4aaf4a] border-dashed' },
  P: { strip: 'bg-[#f5a623] text-white', filled: 'bg-[#fff3e0] text-[#b87314] border-[#f5a623]', empty: 'bg-[#fff3e0] text-[#b87314] border-[#f5a623] border-dashed' },
  M: { strip: 'bg-[#9c27b0] text-white', filled: 'bg-[#f3e5f5] text-[#6a1b7a] border-[#9c27b0]', empty: 'bg-[#f3e5f5] text-[#6a1b7a] border-[#9c27b0] border-dashed' },
  X: { strip: 'bg-[#e53935] text-white', filled: 'bg-[#fce4ec] text-[#b71c1c] border-[#e53935]', empty: 'bg-[#fce4ec] text-[#b71c1c] border-[#e53935] border-dashed' },
  I: { strip: 'bg-[#009688] text-white', filled: 'bg-[#e0f2f1] text-[#00695c] border-[#009688]', empty: 'bg-[#e0f2f1] text-[#00695c] border-[#009688] border-dashed' },
}

export interface FlowRowProps {
  cur: CycleState
  setCur: (updater: (c: CycleState) => CycleState) => void
  vocab: Vocab[]
  slots: SlotView[]
  onOpenSlot: (k: SlotKey) => void
  onClearSlot: (k: SlotKey) => void
  /** 詞彙不存在時新增（沒權限就不給） */
  onCreateVocab?: (kind: string, name: string, assign: (id: string) => void) => void
  showHandInMi: boolean
  onShowHandInMiChange: (v: boolean) => void
  tmu: number | null
  tech: string
  miSentence: string
}

export function FlowRow({
  cur, setCur, vocab, slots, onOpenSlot, onClearSlot, onCreateVocab, showHandInMi, onShowHandInMiChange,
  tmu, tech, miSentence,
}: FlowRowProps) {
  const { t } = useTranslation()
  const gm = cur.seq === 'GM'
  const set = (patch: Partial<CycleState>) => setCur((c) => ({ ...c, ...patch }))
  const byKey = new Map(slots.map((s) => [s.key, s]))
  // 候選物件（只屬於這個 SKU，核准時才進主數據；ADR-040 D2）在選單上標「候選」
  // 每一類的選項只在詞彙清單變了才重建（選單打開時才排序，見 PickerDialog）
  const byKind = useMemo(() => {
    const m = new Map<string, PickerOption[]>()
    for (const v of vocab) {
      const list = m.get(v.kind) ?? []
      list.push({ id: v.id, label: v.name_zh, sub: v.name_en && v.name_en !== v.name_zh ? v.name_en : null,
        tag: v.status === 'candidate' ? t('workbench.slot.candidateTagShort') : null })
      m.set(v.kind, list)
    }
    return m
  }, [vocab, t])
  // 每一格可選的類別合併成一份清單（同一個物件不論當哪個角色都是同一個；ADR-043 D2）
  const byField = useMemo(() => {
    const m = new Map<string, PickerOption[]>()
    for (const [field, kinds] of Object.entries(FIELD_KINDS)) {
      m.set(field, (kinds as readonly string[]).flatMap((k) => byKind.get(k) ?? EMPTY))
    }
    return m
  }, [byKind])
  const vopts = (field: string) => byField.get(field) ?? EMPTY
  const pickNv = (nvKey: NvKey, id: string) => setCur((c) => ({ ...c, nv: { ...c.nv, [nvKey]: id } }))

  const subtotal = subtotalTmu(tmu, cur.freq, cur.simoGroup)
  const isSimo = (cur.simoGroup || '').trim() !== ''
  const summary: Array<{ label: string; node: ReactNode; wide?: boolean }> = [
    { label: t('workbench.summary.seq'),
      node: <span className="bg-blue-100 text-blue-700 rounded px-1.5 py-0.5 text-xs font-medium">{t(`workbench.seq.${cur.seq}`)}</span> },
    { label: t('workbench.summary.hand'), node: <span>{t(handKey(cur.handCode))}</span> },
    { label: t('workbench.summary.baseTmu'), node: <b className="text-base text-[#1a73e8]" data-testid="summary-base-tmu">{tmu ?? '—'}</b> },
    { label: t('workbench.summary.frequency'),
      node: <FrequencyInput value={cur.freq} onChange={(freq) => set({ freq })} className="border rounded w-16 px-1 py-0 text-sm" testId="summary-freq" /> },
    { label: t('workbench.summary.subtotal'), node: <b className="text-base text-red-600" data-testid="summary-subtotal">{subtotal ?? '—'}</b> },
    { label: t('workbench.summary.ctSeconds'), node: <span data-testid="summary-ct">{subtotal != null ? (subtotal * TMU_SEC).toFixed(3) : '—'}</span> },
    { label: t('workbench.summary.simo'),
      node: <span className={isSimo ? 'text-orange-600 font-bold' : ''}>{isSimo ? t('workbench.summary.simoYes') : t('workbench.summary.simoNo')}</span> },
    { label: t('workbench.summary.miSentence'), node: <span className="text-xs text-slate-600" data-testid="summary-mi">{miSentence || '—'}</span>, wide: true },
  ]

  const handBlock = () => (
    <div key="hand" data-testid="flow-item-hand" className="flex flex-col rounded-md border px-1.5 pt-1 pb-1.5 min-w-[80px] max-w-[110px]"
      style={{ background: '#f0e6ff', borderColor: '#c4a8e8' }}>
      <span className="text-[10px] text-slate-500 text-center mb-0.5">{t('workbench.slot.handLabel')}</span>
      <select className="border rounded px-1 py-0.5 text-sm bg-white" value={cur.handCode} data-testid="flow-hand"
        onChange={(e) => set({ handCode: e.target.value })}>
        {['', ...HAND_CODES].map((code) => <option key={code} value={code}>{t(handKey(code))}</option>)}
      </select>
      <label className="flex items-center gap-1 mt-1 text-[10px] text-slate-600 cursor-pointer">
        <input type="checkbox" checked={showHandInMi} onChange={(e) => onShowHandInMiChange(e.target.checked)} />
        {t('workbench.slot.showHandInMi')}
      </label>
    </div>
  )

  const contextBlock = (it: ContextItem) => (
    <div key={it.key} data-testid={`flow-item-${it.key}`} className="flex w-[120px] min-w-[120px] flex-col rounded-md border px-1.5 pt-1 pb-1.5"
      style={{ background: '#fdf8e8', borderColor: '#e0d8c0' }}>
      <span className="text-[10px] text-slate-500 text-center mb-0.5">
        {t(`workbench.slot.context.${it.labelKey}`)}
      </span>
      <div className="w-full min-w-0">
        <PickerDialog options={vopts(it.fieldKey)} value={cur.nv[it.nvKey]} group={`vocab:${it.key}`}
          title={t('picker.title', { field: t(`workbench.slot.context.${it.labelKey}`) })}
          placeholder={t(`workbench.slot.context.${it.labelKey}`)} testId={`picker-${it.key}`}
          onPick={(id) => pickNv(it.nvKey, id)}
          onCreate={onCreateVocab ? (name) => onCreateVocab(it.kinds[0], name, (id) => pickNv(it.nvKey, id)) : undefined} />
      </div>
      {/* 從哪裡空著不是缺資料：起點用目標物所在的位置（ADR-043 D2） */}
      {it.key === 'from' && !cur.nv.from && cur.nv.obj && (
        <span className="mt-0.5 text-[10px] leading-tight text-slate-500 text-center" data-testid="flow-from-implicit">
          {t('workbench.slot.fromImplicit')}</span>
      )}
    </div>
  )

  // 距離格在所有畫面都叫「取得／移動／返回」，不用編號（2027-01-02 裁決第 4 題）；其他格照舊
  const keyOf = (it: SlotItem) => (it.slotKey === 'a0' || it.slotKey === 'a3' || it.slotKey === 'a6' ? t(`workbench.distance.slot.${it.slotKey}`) : it.key)
  const slotBlock = (it: SlotItem) => {
    const clr = SLOT_COLORS[it.param] ?? SLOT_COLORS.A
    const st = byKey.get(it.slotKey) ?? { isFilled: false, abbrev: '—' }
    return (
      <div key={it.key} data-testid={`flow-item-${it.key}`} className="relative flex">
        <button type="button" onClick={() => onOpenSlot(it.slotKey)} title={t(`workbench.slot.modalTitle.${it.slotKey}`)}
          className={`relative flex min-h-[82px] min-w-[84px] max-w-[120px] flex-col overflow-hidden rounded-md border-2 cursor-pointer
            select-none text-left shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md active:scale-95 ${st.isFilled ? clr.filled : clr.empty}`}>
          <span className={`flex items-center justify-between px-2 py-1 text-[10px] font-semibold leading-none ${clr.strip}`}>
            <span data-testid="slot-key">{keyOf(it)}</span>
            {st.isFilled && (
              <span role="button" aria-label={t('workbench.slot.clearAria', { key: keyOf(it) })}
                className="rounded px-1 text-[10px] leading-none text-white/90 hover:bg-black/10"
                onClick={(e) => { e.preventDefault(); e.stopPropagation(); onClearSlot(it.slotKey) }}>✕</span>
            )}
          </span>
          <span className="flex flex-1 flex-col justify-center px-2 py-2">
            <span className="font-bold text-sm leading-none">{st.abbrev}</span>
            <span className="mt-1 text-[9px] leading-tight opacity-80">{t(`workbench.slot.caption.${it.captionKey}`)}</span>
          </span>
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-2" data-testid="flow-editor">
      {/* 動作類型＋摘要列 */}
      <div className="flex flex-wrap items-stretch gap-3">
        <select className="shrink-0 border rounded px-2 text-sm self-center py-1.5" value={cur.seq} data-testid="flow-seq"
          aria-label={t('workbench.builder.seqAriaLabel')}
          onChange={(e) => setCur((c) => migrateSeqState(c, e.target.value as 'GM' | 'CM'))}>
          <option value="GM">{t('workbench.seq.GM')}</option>
          <option value="CM">{t('workbench.seq.CM')}</option>
        </select>
        <div className="flex-1 flex flex-wrap items-center gap-x-5 gap-y-1 rounded-lg border px-4 py-2" data-testid="summary-bar"
          style={{ background: 'linear-gradient(135deg,#f8fbff 0%,#f0f7ff 100%)', borderColor: '#d4e5f7' }}>
          {summary.map((f) => (
            <div key={f.label} className={`flex flex-col ${f.wide ? 'flex-1 min-w-[200px]' : ''}`}>
              <span className="text-[10px] text-slate-400 tracking-wide">{f.label}</span>
              <span className="text-sm font-medium text-slate-700 leading-5">{f.node}</span>
            </div>
          ))}
        </div>
      </div>
      {/* 交錯句型列 */}
      <div className="flex flex-wrap items-stretch gap-1.5 overflow-x-auto pb-1" data-testid="flow-row">
        {(gm ? GM_ITEMS : CM_ITEMS).map((it) =>
          it.type === 'hand' ? handBlock() : it.type === 'context' ? contextBlock(it) : slotBlock(it))}
      </div>
      <div className="text-xs font-mono text-slate-400" data-testid="flow-tech">{tech || '—'}</div>
    </div>
  )
}
