import { buildPayload, distancesOf, mDistances, setDistances, zeroPayloadDistance, type CycleState, type Distances } from '../cycle'
import { sameCycle } from '../drafts/logic'

/**
 * 人只改了距離（或什麼都沒改）時的新 cycle：在**原本的 payload** 上只換 A、M 的距離數值，其他內容（各段 M、重複次數、P 附加、人工指定值）原樣保留。
 * `loaded`＝原本的 payload 載入編輯器的樣子。改了別的格位、或好幾段 M 時改了距離（編輯器只放得下一段）→ null，改用編輯器的內容。
 */
export function withDistancesOnly(payload: unknown, loaded: CycleState, cur: CycleState): Record<string, unknown> | null {
  const slots = (c: CycleState) => zeroPayloadDistance(buildPayload(c, ''))
  if (!sameCycle(slots(loaded), slots(cur))) return null
  const now = distancesOf(payload)
  const want: Distances = { a0: [cur.a0.reach, cur.a0.foot], a6: [cur.a6.reach, cur.a6.foot] }
  if (cur.seq === 'GM') want.a3 = [cur.a3.reach, cur.a3.foot]
  else if (now.m3) {
    want.m3 = mDistances(cur.m)
    if (want.m3.length !== now.m3.length) return null
  }
  return setDistances(payload, want)
}
