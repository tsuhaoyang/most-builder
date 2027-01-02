import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useWiStore } from '../wi-workbench/store'
import { reloadWorksheet } from '../wi-workbench/useSaveWorkspace'

/** 畫面和伺服器對不上（存檔衝突、寫入後沒讀回、等太久）：固定在頁首，說明狀況並提供「重新載入」。有未存檔修改時先確認。 */
export function SyncNotice({ ws }: { ws: string }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const notice = useWiStore((s) => s.notice)
  const writing = useWiStore((s) => !!s.writing[ws])
  const unsaved = useWiStore((s) => s.hasUnsaved())
  const [failed, setFailed] = useState(false)
  if (notice?.ws !== ws) return null

  const reload = () => {
    if (unsaved && !window.confirm(t('workbench.sync.reloadConfirm'))) return
    setFailed(false)
    void useWiStore.getState().runWrite(ws, async () => { setFailed(!(await reloadWorksheet(qc, ws))) })
  }
  return (
    <div role="alert" data-testid="ws-sync-notice" data-kind={notice.kind}
      className="flex w-full flex-wrap items-center gap-2 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-amber-900">
      <span>{t(`workbench.sync.${notice.kind}`)}{failed && ` ${t('workbench.sync.reloadFailed')}`}</span>
      <button type="button" data-testid="ws-reload" disabled={writing} onClick={reload}
        className="rounded border border-amber-400 bg-white px-2 py-0.5 text-xs disabled:opacity-40">
        {t(unsaved ? 'workbench.sync.reloadDiscard' : 'workbench.sync.reload')}
      </button>
    </div>
  )
}
