// 簽核歷程（approver 以上可看）。ADR-039 U4：從清單詳情移到工時表頁步驟 4。
import { useTranslation } from 'react-i18next'
import { useStatusLabel } from './status'
import { useCaseAuditLog } from './api'

/** 稽核日誌有標籤的 action 代碼；其餘（後端新增的動作）原樣顯示代碼，不假造中文。 */
const TRANSLATED_ACTIONS = ['publish', 'approve', 'retire', 'create', 'update', 'clone', 'precedence_replace']

export function AuditTimeline({ processVersionId, userCanPublish }: { processVersionId: string | null; userCanPublish: boolean }) {
  const { t, i18n } = useTranslation()
  const statusLabel = useStatusLabel()
  const { data: auditData, isLoading: auditLoading } = useCaseAuditLog(processVersionId, userCanPublish)
  return (
  <div>
    <h3 className="font-semibold text-sm text-slate-700 mb-2">{t('cases.audit.title')}</h3>
    {!userCanPublish ? (
      <p className="text-xs text-slate-400">{t('cases.audit.needApprover')}</p>
    ) : auditLoading ? (
      <p className="text-sm text-slate-400">{t('cases.audit.loading')}</p>
    ) : !auditData?.items.length ? (
      <p className="text-sm text-slate-400">{t('cases.audit.empty')}</p>
    ) : (
      <ol className="relative border-l border-slate-200 space-y-3 ml-1">
        {auditData.items.map((entry) => (
          <li key={entry.id} className="pl-4 relative">
            <span className="absolute -left-1.5 top-1 w-3 h-3 rounded-full bg-slate-300 border-2 border-white" />
            <p className="text-xs text-slate-400">
              {new Date(entry.created_at).toLocaleString(i18n.language)}
              <span className="ml-2 font-medium text-slate-600">{entry.actor}</span>
            </p>
            <p className="text-sm font-medium text-slate-700">
              {TRANSLATED_ACTIONS.includes(entry.action) ? t(`cases.auditAction.${entry.action}`) : entry.action}
              {entry.from_status && entry.to_status && (
                <span className="ml-1 text-xs text-slate-400 font-normal">
                  {statusLabel(entry.from_status)}
                  {' → '}
                  {statusLabel(entry.to_status)}
                </span>
              )}
            </p>
            {entry.comment && (
              <p className="text-xs text-slate-500 mt-0.5">{entry.comment}</p>
            )}
          </li>
        ))}
      </ol>
    )}
  </div>
  )
}
