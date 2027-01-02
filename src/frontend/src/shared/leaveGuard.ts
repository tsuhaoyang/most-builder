// 離開工時表頁前的確認（2027-01-02）：側欄、切換分頁、返回清單、上一頁／下一頁共用這一支，不各寫一份。
// 有東西會遺失的畫面用 `useLeaveAsk` 登記「離開前要問的話」（沒有要問的就回 null），離開時一次問完；畫面卸載時自動取消登記。
import { useEffect, useSyncExternalStore } from 'react'

type Ask = () => string | null
const asks = new Map<Ask, string | undefined>()
const listeners = new Set<() => void>()
const changed = () => listeners.forEach((f) => f())
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f) } }

let leaving = false
/** 使用者已確認離開、整頁馬上要重載：之後不再問（含瀏覽器的離開詢問）。 */
export const startLeaving = (): void => { leaving = true }

/** 現在離開會遺失的東西（每種一句）；空的＝可以直接離開。重新整理／關閉分頁也看這個。 */
export const pendingLeave = (): string[] => leaving ? [] : [...new Set([...asks.keys()].map((a) => a()).filter((x): x is string => !!x))]

/** 有沒存檔或沒套用的修改就先問；回傳能不能離開。 */
export function confirmLeave(): boolean {
  const list = pendingLeave()
  return !list.length || window.confirm(list.join('\n'))
}

/** 右側抽屜有沒套用的修改時：改的是哪一列、離開要問的話。沒有就是 null。 */
export function pendingDrawer(): { rowId: string; ask: string } | null {
  for (const [a, rowId] of asks) {
    const ask = rowId === undefined ? null : a()
    if (ask) return { rowId: rowId!, ask }
  }
  return null
}

/** 同 `pendingDrawer`，只回是哪一列，而且會跟著更新：套用、關掉抽屜後變成 null。 */
export const usePendingDrawerRow = (): string | null => useSyncExternalStore(subscribe, () => pendingDrawer()?.rowId ?? null)

/** 畫面還掛著的期間登記；`ask` 在要離開的當下才呼叫，請在裡面讀最新狀態。`rowId`：抽屜正在改的列。 */
export function useLeaveAsk(ask: Ask, rowId?: string): void {
  useEffect(() => { asks.set(ask, rowId); changed(); return () => { asks.delete(ask); changed() } }, [ask, rowId])
}
