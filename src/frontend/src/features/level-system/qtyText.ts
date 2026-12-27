// atomic 次數預警的白話句（畫面上方、右欄、建立當下的提示共用）。
import type { TFunction } from 'i18next'
import type { AtomicQtyIssue } from './precedenceLogic'

/** rowNo：動作 id → 工時表序號（找不到顯示 ?）。 */
export function qtyText(t: TFunction, i: AtomicQtyIssue, rowNo: ReadonlyMap<string, number>): string {
  return t('levelSystem.prec.qty.warn', {
    n: i.atomic.replace(/^\D+/, ''),
    list: i.bad.map(b => t('levelSystem.prec.qty.item', { no: rowNo.get(b.id) ?? '?', q: b.q })).join(t('levelSystem.listSeparator')),
  })
}
