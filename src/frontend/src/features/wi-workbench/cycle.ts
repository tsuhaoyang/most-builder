// 精確編輯的 cycle 狀態 + 轉 CycleIn payload + 敘述（移植 html_con 的 payload()/shortNarr）
//
// 本檔的顯示字串走 i18next 單例（`workbench.aBand.*` / `workbench.narrPreview.*`）：
// 這些是模組層級的純函式、拿不到 `useTranslation()`，但呼叫端都是元件的 render
// 路徑，語言切換時會跟著重繪。
import i18n from '../../shared/i18n/i18n'
/** G 格「拿取(收集)」＝一次拿多個；標準 WI 一次只能拿一個，選了要提醒（ADR-049 2026-12-31 追記；後端同名常數在 row_checks.py）。 */
export const G_COLLECT_CODE = 'g_pick_collect'

export interface ASlot { reach: number; twist: number; foot: number }
export type CycleSeq = 'GM' | 'CM'

export interface CycleState {
  seq: CycleSeq
  handCode: string
  freq: number
  simoGroup: string
  /** component / where 僅供敘述與顯示（交錯句型的情境欄）；buildPayload 不讀取 nv */
  nv: { obj: string; from: string; to: string; component: string; where: string }
  a0: ASlot; b1: string | null; g: string; gMod: Record<string, boolean>; gRepeat: number
  a3: ASlot; b4: string | null; p_base: string; p_addons: string[]; precision: boolean; pRepeat: number
  /** `all`：原本有好幾段 M 時各段的距離（編輯器只顯示第一段；`mDistances`）。buildPayload 不讀取 */
  m: { verb: string; distance: number; angle: number; rev: number; dia: number; all?: number[] }
  x: string; x_sec: number; xRepeat: number; i: string
  a6: ASlot
}

export const defaultCycle = (): CycleState => ({
  seq: 'GM', handCode: 'RH', freq: 1, simoGroup: '',
  nv: { obj: '', from: '', to: '', component: '', where: '' },
  a0: { reach: 0, twist: 0, foot: 0 }, b1: null, g: '', gMod: {}, gRepeat: 1,
  a3: { reach: 0, twist: 0, foot: 0 }, b4: null, p_base: '', p_addons: [], precision: false, pRepeat: 1,
  m: { verb: '', distance: 30, angle: 90, rev: 1, dia: 10 }, x: 'x_none', x_sec: 0, xRepeat: 1, i: 'i_none',
  a6: { reach: 0, twist: 0, foot: 0 },
})

const DEFAULT_B_MOVE_CODE = 'b_eye'
const DEFAULT_P_BASE_CODE = 'p_place_none'

export function migrateSeqState(current: CycleState, nextSeq: CycleSeq): CycleState {
  if (current.seq === nextSeq) return current

  if (nextSeq === 'GM') {
    return {
      ...current,
      seq: 'GM',
      nv: { ...current.nv, where: '' },
      b4: current.b4 ?? DEFAULT_B_MOVE_CODE,
      p_base: current.p_base || (current.nv.to ? DEFAULT_P_BASE_CODE : ''),
      p_addons: [],
      precision: false,
      pRepeat: 1,
      m: { ...defaultCycle().m },
      x: 'x_none',
      x_sec: 0,
      xRepeat: 1,
      i: 'i_none',
    }
  }

  return {
    ...current,
    seq: 'CM',
    a3: { ...defaultCycle().a3 },
    b4: null,
    p_base: '',
    p_addons: [],
    precision: false,
    pRepeat: 1,
  }
}

export interface ABand { max_value: number | null; index: number }
export function aBandOpts(bands: ABand[], comp: 'reach' | 'twist' | 'foot') {
  const deg = comp === 'twist'
  const none = comp === 'reach' ? 'noneReach' : deg ? 'noneTwist' : 'noneFoot'
  const out = [{ v: 0, l: i18n.t(`workbench.aBand.${none}`) }]
  for (const b of bands) {
    const v = b.max_value == null ? 999 : b.max_value
    const key = b.max_value == null ? (deg ? 'openDeg' : 'openCm') : (deg ? 'deg' : 'cm')
    out.push({ v, l: i18n.t(`workbench.aBand.${key}`, { value: b.max_value, index: b.index }) })
  }
  return out
}

/**
 * 把一個原始公分數字歸入最接近的 band 值（ASlot.reach/foot 只接受離散 band 值，
 * 不接受任意 cm）。邏輯與 ADistanceSelector 的 manual cm 輸入落檔一致：取第一個
 * cm ≤ maxCm 的 band；全部超過則落最末開放檔。DSX 建議距離（原始 cm）填入 a3 前
 * 需先過這一關，否則寫入的值不對應任何 band，畫面會顯示「未選」。
 */
export function cmToBandValue(cm: number, bands: ABand[]): number {
  if (bands.length === 0) return 0
  for (const b of bands) {
    const maxCm = b.max_value == null ? Infinity : b.max_value
    if (cm <= maxCm) return b.max_value == null ? 999 : b.max_value
  }
  return bands[bands.length - 1].max_value ?? 999
}

const A = (s: ASlot) => ({ reach_cm: s.reach || 0, twist_deg: s.twist || 0, foot_cm: s.foot || 0 })

/** 標「此動作無距離」＝距離一律是 0（Howard 2027-01-02）：清掉伸手、腳步與 M 的移動距離；手轉角度、動作、重複次數不動。 */
export function zeroDistance(c: CycleState): CycleState {
  const a = (s: ASlot): ASlot => ({ ...s, reach: 0, foot: 0 })
  return { ...c, a0: a(c.a0), a3: a(c.a3), a6: a(c.a6), m: c.m.verb ? withMDistances(c.m, mDistances(c.m).map(() => 0)) : c.m }
}
/** M 各段的距離；人改過顯示的那一段就只剩那一段（編輯器放不下其他段）。 */
export const mDistances = (m: CycleState['m']): number[] => (m.all && m.all[0] === m.distance ? m.all : [m.distance])
export const withMDistances = (m: CycleState['m'], v: number[]): CycleState['m'] => ({ ...m, distance: v[0], ...(m.all ? { all: v } : {}) })

/** 同上，直接改存檔格式的 cycle：編輯器放不下的內容（多個 M 分量、人工指定值）原樣保留。與後端 `no_distance.zero_distances` 一致。 */
export function zeroPayloadDistance(p: unknown): Record<string, unknown> {
  const out = { ...((p ?? {}) as Record<string, unknown>) }
  for (const k of ['a0', 'a3', 'a6']) if (out[k]) out[k] = { ...(out[k] as object), reach_cm: 0, foot_cm: 0 }
  const m3 = out.m3 as { m_components?: object[] } | null | undefined
  if (m3?.m_components?.length) out.m3 = { ...m3, m_components: m3.m_components.map(x => ({ ...x, distance_cm: 0 })) }
  return out
}

/** 各格的距離（公分）：A＝[伸手, 腳步]，M＝各分量。鍵與後端 `slot_values` 相同。 */
export type Distances = Partial<Record<'a0' | 'a3' | 'm3' | 'a6', number[]>>
export function distancesOf(p: unknown): Distances {
  const c = (p ?? {}) as Record<string, { reach_cm?: number; foot_cm?: number; m_components?: Array<{ distance_cm?: number }> } | null | undefined>
  const out: Distances = {}
  for (const k of ['a0', 'a3', 'a6'] as const) if (c[k]) out[k] = [c[k]?.reach_cm || 0, c[k]?.foot_cm || 0]
  if (c.m3?.m_components?.length) out.m3 = c.m3.m_components.map(x => x.distance_cm || 0)
  return out
}
/** `was` 裡有距離、現在是 0 的格位：標「無距離」清掉的。 */
export function clearedDistances(was: Distances | null | undefined, now: Distances): Distances {
  return Object.fromEntries(Object.entries(was ?? {}).filter(([k, v]) =>
    Array.isArray(v) && v.some(x => x > 0) && !(now[k as keyof Distances] ?? []).some(x => x > 0)))
}

/** 只換 A、M 的距離數值，值相同的格位原樣不動；M 分量數不同的不換。 */
export function setDistances(p: unknown, want: Distances): Record<string, unknown> {
  const out = { ...((p ?? {}) as Record<string, unknown>) }
  const now = distancesOf(p)
  for (const [k, v] of Object.entries(want)) {
    if (k === 'm3' && !now.m3) continue
    const old = now[k as keyof Distances] ?? [0, 0]
    if (v.length !== old.length || v.every((x, i) => x === old[i])) continue
    const slot = out[k] as { m_components?: object[] } | null | undefined
    out[k] = k === 'm3' ? { ...slot, m_components: slot?.m_components?.map((x, i) => (v[i] === old[i] ? x : { ...x, distance_cm: v[i] })) }
      : { twist_deg: 0, ...slot, reach_cm: v[0], foot_cm: v[1] }
  }
  return out
}
/** 把標「無距離」清掉的距離放回去，只放現在仍是 0 的格位。 */
export const putBackDistances = (p: unknown, was: Distances | null | undefined) => setDistances(p, clearedDistances(was, distancesOf(p)))

export function buildPayload(c: CycleState, ruleSetCode: string): Record<string, unknown> {
  const gm = c.seq === 'GM'
  const p: Record<string, unknown> = {
    seq: c.seq, rule_set_code: ruleSetCode,
    a0: A(c.a0), b1: { b_code: c.b1 }, g2: { g_code: c.g || null, modifiers: c.gMod || {}, repeat_count: c.gRepeat }, a6: A(c.a6),
  }
  if (gm) {
    p.a3 = A(c.a3); p.b4 = { b_code: c.b4 }
    p.p5 = { p_base_code: c.p_base || null, p_addon_codes: c.p_addons || [], precision: !!c.precision, repeat_count: c.pRepeat }
  } else {
    p.m3 = { m_components: c.m.verb ? [{ verb_code: c.m.verb, distance_cm: c.m.distance, angle_deg: c.m.angle, revolutions: c.m.rev, diameter_cm: c.m.dia }] : [] }
    p.x4 = { x_code: c.x || 'x_none', x_seconds: c.x_sec || 0, ...(c.xRepeat > 1 ? { repeat_count: c.xRepeat } : {}) }
    p.i5 = { i_code: c.i || 'i_none' }
  }
  return p
}

// CycleIn payload → CycleState（範本插入用；buildPayload 的逆向）
export function payloadToState(p: Record<string, any>): CycleState { // eslint-disable-line @typescript-eslint/no-explicit-any
  const s = defaultCycle()
  s.seq = p.seq === 'CM' ? 'CM' : 'GM'
  const toA = (o: any): ASlot => ({ reach: o?.reach_cm || 0, twist: o?.twist_deg || 0, foot: o?.foot_cm || 0 }) // eslint-disable-line @typescript-eslint/no-explicit-any
  s.a0 = toA(p.a0); s.a6 = toA(p.a6)
  // 數值欄一律 ??（不可 ||）：0 是後端的合法值（MComponent schema 預設 distance_cm=0
  // ——compiler 對「沒講距離」的 CM 就編出 0）。|| 會把 0 靜默換成前端寫死的預設，
  // 等於前端捏造使用者/AI 從未提出的格位值（違反 DISC-06／No fake defaults）。
  s.g = p.g2?.g_code || ''; s.gMod = p.g2?.modifiers || {}; s.gRepeat = p.g2?.repeat_count ?? 1; s.b1 = p.b1?.b_code ?? null
  if (s.seq === 'GM') {
    s.a3 = toA(p.a3); s.b4 = p.b4?.b_code ?? null
    s.p_base = p.p5?.p_base_code || ''; s.p_addons = p.p5?.p_addon_codes || []; s.precision = !!p.p5?.precision; s.pRepeat = p.p5?.repeat_count ?? 1
  } else {
    const m = (p.m3?.m_components || [])[0] || {}
    s.m = { verb: m.verb_code || '', distance: m.distance_cm ?? 30, angle: m.angle_deg ?? 90, rev: m.revolutions ?? 1, dia: m.diameter_cm ?? 10 }
    s.x = p.x4?.x_code || 'x_none'; s.x_sec = p.x4?.x_seconds || 0; s.xRepeat = p.x4?.repeat_count ?? 1; s.i = p.i5?.i_code || 'i_none'
  }
  if (typeof p.frequency === 'number' && p.frequency > 0) {
    s.freq = p.frequency
  }
  return s
}

const HAND_CODES = ['RH', 'LH', 'BH']
// showHand=false 時省略使用手（「顯示於MI」checkbox 未勾）；component/where 為空時輸出與舊版完全一致
//
// 這是**簡化版預覽句**，權威敘事在後端 `most_engine/narrative.py`／`narrative_en.py`。
// 英文樣板刻意對齊後端的工業 METHOD 慣例（祈使句＋手別代碼前綴 `RH:`，ADR-032 D7.3），
// 不用 "The right hand grasps…" 那種主謂句——否則同一個動作在預覽與正式敘事會給
// 使用者兩種印象。手別在英文因此顯示成代碼（`workbench.handShort`），與後端一致。
export function shortNarr(c: CycleState, label: (kind: string, code: string) => string, vname: (kind: string, id: string) => string, showHand = true): string {
  const t = (k: string, v?: Record<string, unknown>) => i18n.t(`workbench.narrPreview.${k}`, v ?? {})
  const hand = showHand && HAND_CODES.includes(c.handCode) ? i18n.t(`workbench.handShort.${c.handCode}`) : ''
  const g = label('g', c.g) || t('get')
  const act2 = c.seq === 'GM' ? (label('p_base', c.p_base) || t('place')) : (label('m_verb', c.m.verb) || t('move'))
  const comp = vname('component', c.nv.component || '')
  const obj = vname('object', c.nv.obj) || t('object')
  const objPart = comp ? t('objOfComponent', { obj, component: comp }) : obj
  // 從哪裡空著：起點是目標物所在的位置（例：起子在工具區），不是缺資料——句子不寫「從…」，與後端正式敘事一致
  const fromName = vname('from', c.nv.from)
  const fields = {
    hand,
    fromPart: fromName ? t('fromPart', { from: fromName }) : '',
    g,
    obj: objPart,
    act: act2,
    to: vname('to', c.nv.to) || t('to'),
  }
  const base = hand ? t('base', fields) : t('baseNoHand', fields)
  const where = c.seq === 'CM' ? vname('to', c.nv.where || '') : ''
  return where ? t('withWhere', { base, where }) : base
}
