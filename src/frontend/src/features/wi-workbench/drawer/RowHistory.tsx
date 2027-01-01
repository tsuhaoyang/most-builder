// 抽屜的「處理紀錄」分頁（ADR-041 §2.2、§3.3）：一列的歷史（`row_events`），新的在前。
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { apiGet } from '../../../shared/api/client'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import type { components } from '../../../shared/types/api'
import { dynKey } from '../distance/DistancePanel'

export type RowEvents = components['schemas']['RowEventsOut']

export const rowEventsKey = (ws: string, row: string) => ['row-events', ws, row] as const

export function useRowEvents(worksheetId: string, rowId: string) {
  return useQuery({
    queryKey: rowEventsKey(worksheetId, rowId),
    queryFn: () => apiGet<RowEvents>(`/api/v2/worksheets/${worksheetId}/rows/${rowId}/events`),
    enabled: !!worksheetId && !!rowId,
  })
}

export function RowHistory({ worksheetId, rowId }: { worksheetId: string; rowId: string }) {
  const { t, i18n } = useTranslation()
  const q = useRowEvents(worksheetId, rowId)
  if (q.isLoading) return <p className="text-sm text-slate-500">{t('workbench.drawer.historyLoading')}</p>
  if (q.isError) return <p className="text-sm text-red-600">{resolveErrorMessage(q.error, i18n)}</p>
  const items = Array.isArray(q.data?.items) ? q.data!.items : []
  if (!items.length) return <p className="text-sm text-slate-500" data-testid="row-history-empty">{t('workbench.drawer.historyEmpty')}</p>
  const fmt = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'short' })
  const when = (iso: string) => {
    const d = new Date(iso)
    return Number.isNaN(d.getTime()) ? iso : fmt.format(d)
  }
  return (
    <ol className="space-y-1 text-sm" data-testid="row-history">
      {items.map((e, i) => (
        <li key={i} className="flex flex-wrap items-baseline gap-2 border-b py-1" data-testid="row-history-item">
          <span className="font-medium">{t(dynKey(i18n, 'workbench.drawer.stage', e.stage))}</span>
          <span className="text-xs text-slate-500">{t(dynKey(i18n, 'workbench.drawer.outcome', e.outcome))}</span>
          <span className="text-xs text-slate-400">{when(e.occurred_at)}</span>
          <span className="text-xs text-slate-400">{e.actor}</span>
          {typeof e.detail?.adopted_from === 'string' && (
            <span className="text-xs text-slate-500" data-testid="row-history-adopted">
              {t(e.detail.adopted_from === rowId ? 'workbench.drawer.adoptedHere' : 'workbench.drawer.adoptedAlong')}</span>
          )}
          {e.changes && Object.keys(e.changes).length > 0 && (
            <span className="text-xs text-slate-500">{t('workbench.drawer.changedFields', {
              fields: Object.keys(e.changes).map(f => t(dynKey(i18n, 'workbench.drawer.field', f))).join(', '),
            })}</span>
          )}
        </li>
      ))}
    </ol>
  )
}
