/**
 * 物件類別與每一格可選的類別（ADR-043 D1、D2；後端正本 `services/v2/vocab_kinds.py`）。
 * 零件只能歸拿料區、工具只能歸工具區、地點任何區、手不歸區。
 */
export const VOCAB_KINDS = ['part', 'tool', 'place', 'hand'] as const
export type VocabKind = (typeof VOCAB_KINDS)[number]

/** 每一格可選的類別；第一個是「＋ 新增」時建立的類別。 */
export const FIELD_KINDS = {
  target: ['part', 'tool'],
  component: ['part'],
  from: ['place', 'part', 'tool', 'hand'],
  to: ['place', 'part', 'tool', 'hand'],
  tool: ['tool'],
} as const satisfies Record<string, readonly VocabKind[]>

const ZONE_RULES: Record<VocabKind, readonly string[] | null> = {
  part: ['pick'],
  tool: ['tool'],
  place: null,
  hand: [],
}

/** 這個類別能不能歸到這種區域。 */
export function zoneAllowed(kind: string, zoneType: string): boolean {
  const rule = ZONE_RULES[kind as VocabKind]
  if (rule === undefined) return false
  return rule === null || rule.includes(zoneType)
}
