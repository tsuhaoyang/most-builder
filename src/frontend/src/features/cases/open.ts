// 從清單或首頁打開一份工時表（ADR-039）：寫入 activeWs 與狀態列資訊，切到工時表頁的指定步驟。
import { useWorkspace, type WorksheetStep } from '../../shared/workspace'
import type { CaseOut, CaseVersionBrief } from './api'

export function openWorksheet(item: CaseOut, view?: CaseVersionBrief, step?: WorksheetStep) {
  const v = view ?? { worksheet_id: item.worksheet_id, version_no: item.version_no, status: item.status }
  const ws = useWorkspace.getState()
  ws.setActiveCase(v.worksheet_id, {
    processName: item.process_name,
    productName: item.product_name,
    skuName: item.sku_name,
    versionNo: v.version_no,
    status: v.status,
  })
  if (step) ws.setWorksheetStep(step)
  window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'wi' }))
}
