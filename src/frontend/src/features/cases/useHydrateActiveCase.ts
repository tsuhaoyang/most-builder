// 深連結／重新整理／上一頁進到工時表頁時沒有案件情境（狀態列的流程名、產品、版本、狀態）。
// 從工時表清單補上；清單查不到（超過 API 預設筆數或無權）就維持原樣，狀態列顯示「編輯中」。
import { useEffect } from 'react'
import { useWorkspace } from '../../shared/workspace'
import { useCases } from './api'

export function useHydrateActiveCase(tab: string) {
  const ws = useWorkspace((s) => s.activeWs)
  const meta = useWorkspace((s) => s.activeCaseMeta)
  const need = tab === 'wi' && !!ws && !meta
  const { data } = useCases({ status: '', mine: false, enabled: need })
  useEffect(() => {
    if (!need || !data) return
    for (const item of data.items) {
      const v = item.versions.find((x) => x.worksheet_id === ws)
      if (v) {
        useWorkspace.getState().setActiveCase(ws, {
          processName: item.process_name, productName: item.product_name, skuName: item.sku_name,
          versionNo: v.version_no, status: v.status,
        })
        return
      }
    }
  }, [need, data, ws])
}
