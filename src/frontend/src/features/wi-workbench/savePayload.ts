// 存檔 payload builder（ADR-035 D10 F1）：從 WiWorkbench.doSave 抽出，作業版與工時表共用同一份 body。
// body 除每列多 wi_group 外，與抽出前逐鍵相同（回歸：e2e/wp12-lb-tags.spec.ts）。
import type { Row } from './store'
import type { LevelPayloadRow } from '../level-system/logic'

export interface SaveBody {
  base_revision?: number
  rows: Array<Record<string, unknown>>
}

/** rows（wi 狀態）＋ levelPayload（derive() 輸出，逐列對應）→ PUT /worksheets/{id} 的 body。 */
export function buildSaveBody(
  rows: Row[],
  levelPayload: LevelPayloadRow[],
  baseRevision: number | null,
): SaveBody {
  return {
    base_revision: baseRevision ?? undefined,
    rows: rows.map((r, i) => {
      const e = (levelPayload[i] || {}) as Partial<LevelPayloadRow>
      return {
        id: r.id, seq_no: i + 1, hand: r.handCode || null,
        sub_activity: r.subActivity ?? null,
        key_parts: r.keyParts ?? null,
        object_vocab_id: r.nv.obj || null,
        tool_vocab_id: r.toolVocab ?? null,   // ADR-035 D10：帶回工具，否則存檔後工具生命週期消失
        from_vocab_id: r.nv.from || null, to_vocab_id: r.nv.to || null,
        component_vocab_id: r.nv.component || null,   // ADR-040 V2
        frequency: r.freq, simo_group_id: r.simoGroup || null,
        // Backend regenerates narrative_zh/narrative_en from the pinned rule-set; never send
        // the locale-dependent display selection back as the Chinese narrative input.
        narrative: r.narr || null,
        wi_group: r.wiGroup ?? null,   // ADR-035 D10：作業名稱
        cycle: r.payload,
        // ADR-038 D6：只帶使用者在畫面上改過的距離狀態；沒改的不帶，後端保留既有值（也讓 confirmed 的退回規則生效）
        ...(r.distanceStatusChanged ? { distance_status: r.distanceStatus ?? null } : {}),
        // 標「無距離」清掉的距離：後端記進處理紀錄，重新載入後改回未標示才放得回
        ...(r.distanceStatus === 'not_applicable' || r.distanceStatus === 'manual' ? { cleared_distance: r.clearedDistance ?? null } : {}),
        level: {
          // derive() 對非鏈首成員明確回 level=null／ascription=null（＝繼承所屬 chain）。
          // 過去這裡用 `?? String(i+1)`／`?? 'main'` 會把 null 竄改成各自不同的層號，
          // 造成投影 R2_REDEFINE／R7_NON_DECREASING（載入即 E_LEVEL_INVALID）。改為忠實保留 derive 值。
          coefficient: e.coefficient ?? 1,
          ascription: 'ascription' in e ? (e.ascription ?? null) : 'main',
          level: 'level' in e ? (e.level ?? null) : String(i + 1),
          countersignature: e.countersignature ?? null, parent_countersignature: e.parent_countersignature ?? null,
          order: e.order ?? null, number: e.number ?? null, number_count: e.number_count ?? null,
          machine_count: 1, manpower: 1,
          // WP12（ADR-035）LB projection tags — 預設對齊 LevelFieldsIn（字串 ?? null、bool ?? false）
          worker_cub: e.worker_cub ?? null, offline: e.offline ?? false, segment: e.segment ?? null,
          station_pin: e.station_pin ?? null, is_general: e.is_general ?? false, general_role: e.general_role ?? null,
          merge_lock: e.merge_lock ?? false, action_type: e.action_type ?? null,
          machine_unattended: e.machine_unattended ?? null,  // 三態（ADR-035 D10 §3.4）
        },
      }
    }),
  }
}
