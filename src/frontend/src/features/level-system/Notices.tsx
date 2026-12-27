// ADR-035 D10 F5：通知面板（Notices）。render buildNotices 的有序清單（ask→err→warn）。
// ADR-046 起不再有「作業」模型，提問的動作只剩機台時間三態；顯示字串一律 t('levelSystem.*')；t/rowNarr 產物不入 store。
import { useTranslation } from 'react-i18next'
import { useWiStore } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { useLevelStore } from './store'
import { usePrecedenceStore } from './precedenceStore'
import { buildNotices, type Notice } from './notices'
import type { LbReport } from './api'

interface Props {
  report: LbReport | null
  editable: boolean
  dismissed: Set<string>
  onDismiss: (key: string) => void
  onGoto: (wiRowId: string) => void
}

export function Notices({ report, editable, dismissed, onDismiss, onGoto }: Props) {
  const { t } = useTranslation()
  const rows = useWiStore(s => s.rows)
  const setMachineUnattended = useLevelStore(s => s.setMachineUnattended)
  const levelMap = useLevelStore(s => s.levelMap)
  const rowNarr = useRowNarr()

  // wi_row_id → 「第 n 步『…』」標籤（rowNarr 產物不入 store）
  const stepOf = (wiRowId: string): string => {
    const i = rows.findIndex(r => r.id === wiRowId)
    if (i < 0) return ''
    const r = rows[i]
    const text = (r && rowNarr(r)) || ''
    return text
      ? t('levelSystem.jobs.stepLabel', { n: i + 1, text })
      : t('levelSystem.jobs.stepShort', { n: i + 1 })
  }

  const notices = buildNotices(report, [], { t, stepOf })
    // H_MACHINE_TIME 不吃 dismissed：回答了（每一列都不是「未回答」）就消失；其餘依 dismissed 隱藏。
    .filter(n => n.kind === 'H_MACHINE_TIME'
      ? (n.wiRowIds ?? []).some(id => (levelMap[id]?.machineUnattended ?? null) === null)
      : !dismissed.has(n.key))

  // 「是／否」：機台時間是三態回答；其他提問（例如同一批人）在 ADR-046 之後只會留在舊報告裡，按了只是關掉。
  const onYes = (n: Notice) => {
    if (n.kind === 'H_MACHINE_TIME') usePrecedenceStore.getState().editAttrs(() => (n.wiRowIds ?? []).forEach(id => setMachineUnattended(id, true)))  // 不用顧
    else onDismiss(n.key)
  }

  const onNo = (n: Notice) => {
    if (n.kind === 'H_MACHINE_TIME') { usePrecedenceStore.getState().editAttrs(() => (n.wiRowIds ?? []).forEach(id => setMachineUnattended(id, false))); return }  // 要顧
    onDismiss(n.key)
  }

  const style: Record<string, string> = {
    ask: 'bg-sky-50 border-sky-200 text-sky-900',
    err: 'bg-red-50 border-red-200 text-red-900',
    warn: 'bg-amber-50 border-amber-200 text-amber-900',
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-2 space-y-1" data-testid="notices">
      <div className="flex items-baseline gap-2">
        <h4 className="text-sm font-semibold text-slate-700">{t('levelSystem.jobs.notices.title')}</h4>
        <span className="text-[11px] text-slate-400">{t('levelSystem.jobs.notices.hint')}</span>
      </div>
      {notices.length === 0 ? (
        <div className="text-xs text-slate-400 px-1 py-2">{t('levelSystem.jobs.notices.none')}</div>
      ) : (
        <ul className="space-y-1">
          {notices.map(n => (
            <li
              key={n.key}
              data-testid={`notice-${n.key}`}
              className={`flex items-start gap-2 rounded border px-2 py-1.5 text-xs ${style[n.type]}`}>
              <span className="flex-1">{n.text}</span>
              {editable && (
                <div className="flex items-center gap-1 shrink-0">
                  {n.type === 'ask' && (
                    <>
                      <button
                        data-testid="notice-yes"
                        className="text-[11px] border rounded px-1.5 py-0.5 bg-white hover:bg-slate-50"
                        onClick={() => onYes(n)}>
                        {n.kind === 'H_MACHINE_TIME'
                          ? t('levelSystem.hints.H_MACHINE_TIME.yes')
                          : t(`levelSystem.hints.${n.kind}.yes`)}
                      </button>
                      <button
                        data-testid="notice-no"
                        className="text-[11px] border rounded px-1.5 py-0.5 bg-white hover:bg-slate-50"
                        onClick={() => onNo(n)}>
                        {n.kind === 'H_MACHINE_TIME'
                          ? t('levelSystem.hints.H_MACHINE_TIME.no')
                          : t('levelSystem.jobs.notices.no')}
                      </button>
                    </>
                  )}
                  {(n.type === 'err' || n.type === 'warn') && (n.wiRowIds?.length ?? 0) > 0 && (
                    <button
                      data-testid="notice-goto"
                      className="text-[11px] border rounded px-1.5 py-0.5 bg-white hover:bg-slate-50"
                      onClick={() => onGoto(n.wiRowIds![0])}>
                      {t('levelSystem.jobs.notices.goto')}
                    </button>
                  )}
                  {n.type === 'warn' && (
                    <button
                      className="text-[11px] border rounded px-1.5 py-0.5 bg-white hover:bg-slate-50"
                      onClick={() => onDismiss(n.key)}>
                      {t('levelSystem.jobs.notices.ok')}
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
