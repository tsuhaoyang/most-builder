// 產線視角（line view）。ADR-046：依「線」的先後層次（最長路徑）由上而下排開，同一層＝可以同時做；
// group 合成一個方塊（同站），標出通用動作的線頭（take_unit）與每站開頭／結尾（scanner／transport）。
// 顯示字串一律 t('levelSystem.jobs.line.*')；rowNarr/t 產物不入 store。
import { Trans, useTranslation } from 'react-i18next'
import { useWiStore } from '../wi-workbench/store'
import { useRowNarr } from '../wi-workbench/useRowNarr'
import { useLevelStore } from './store'
import { usePrecedenceStore } from './precedenceStore'
import { cardsOf, depthOf } from './precedenceLogic'
import type { LbReport } from './api'

export function LineView({ report }: { report: LbReport | null }) {
  const { t } = useTranslation()
  const rows = useWiStore(s => s.rows)
  const levelMap = useLevelStore(s => s.levelMap)
  const model = usePrecedenceStore(s => s.model)
  const rowNarr = useRowNarr()

  const order = rows.map(r => r.id)
  const rowById = new Map(rows.map(r => [r.id, r]))
  const depth = depthOf(model, order)
  const isGeneral = (id: string) => !!levelMap[id]?.isGeneral
  // 通用動作自己不排進層次（每台一次／每站一次），只在上下標出來
  const cards = cardsOf(model, order)
    .map(c => ({ ...c, ids: c.ids.filter(id => !isGeneral(id)) }))
    .filter(c => c.ids.length > 0)

  const narr = (id: string): string => { const r = rowById.get(id); return (r && rowNarr(r)) || t('levelSystem.jobs.unnamed') }
  const cardName = (ids: string[]): string => {
    const first = rowById.get(ids[0])
    return first?.wiGroup || first?.sourceText || narr(ids[0])
  }
  const generalText = (role: string): string | null => {
    for (const r of rows) if (levelMap[r.id]?.isGeneral && levelMap[r.id]?.generalRole === role) return narr(r.id)
    return null
  }
  const headText = generalText('take_unit')
  const startText = generalText('scanner')
  const endText = generalText('transport')

  const reportRow = (id: string) => report?.rows.find(r => r.wi_row_id === id)
  const secondsOf = (ids: string[]): number => ids.reduce((s, id) => {
    const rr = reportRow(id)
    if (rr) return s + rr.duration_ms_total / 1000
    const r = rowById.get(id)
    return s + (r ? r.seconds * (r.freq || 1) : 0)
  }, 0)
  const totalHumanSeconds = report
    ? report.rows.reduce((s, r) => s + r.duration_ms_total / 1000, 0)
    : rows.reduce((s, r) => s + r.seconds * (r.freq || 1), 0)

  const bandOf = (ids: string[]): number => Math.min(...ids.map(id => depth[id] ?? 0))
  const bands = [...new Set(cards.map(c => bandOf(c.ids)))].sort((a, b) => a - b)

  const errCount = report?.errors.length ?? 0
  const tasksOut = report?.tasks_out ?? 0

  const blockCls = (ids: string[], sameStation: boolean): string => {
    if (ids.every(id => levelMap[id]?.offline)) return 'bg-slate-100 border-slate-300 text-slate-500'
    const pins = ids.map(id => levelMap[id]?.stationPin)
    if (pins.every(p => p !== '' && p != null) && new Set(pins).size === 1) return 'bg-indigo-50 border-indigo-200'
    if (sameStation) return 'bg-amber-50 border-amber-200'
    return 'bg-white border-slate-200'
  }

  const marker = (text: string, testid: string, i18nKey: string) => (
    <div data-testid={testid} className="text-[11px] font-semibold text-amber-700 bg-amber-50 border border-amber-200 rounded px-2 py-1">
      {t(i18nKey, { text })}
    </div>
  )

  return (
    <div className="space-y-1" data-testid="line-view">
      <p className="text-xs text-slate-500">{t('levelSystem.jobs.line.hint')}</p>
      {headText && marker(headText, 'line-head', 'levelSystem.jobs.line.head')}
      {startText && marker(startText, 'line-station-start', 'levelSystem.jobs.line.stationStart')}

      {bands.map((band, bi) => (
        <div key={band} className="rounded-lg border border-slate-200 bg-slate-50/60 p-2">
          <div className="flex items-center gap-2 mb-1">
            <span className="text-[11px] font-semibold px-1.5 py-0.5 rounded bg-slate-200 text-slate-700">{bi + 1}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {cards.filter(c => bandOf(c.ids) === band).map(c => (
              <div key={c.key} data-testid={`line-block-${c.key}`} className={`w-52 rounded-lg border p-2 space-y-1 ${blockCls(c.ids, !!c.gkey)}`}>
                <div className="text-sm font-medium truncate">
                  {c.ids.every(id => levelMap[id]?.offline) && '⏸ '}{c.gkey && '🏭 '}{cardName(c.ids)}
                </div>
                <div className="text-[11px] text-slate-500">
                  {t('levelSystem.jobs.card.meta', { steps: c.ids.length, seconds: Math.round(secondsOf(c.ids)).toString() })}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}

      {endText && marker(endText, 'line-station-end', 'levelSystem.jobs.line.stationEnd')}

      <div className="text-xs text-slate-600 pt-1">
        <Trans i18nKey="levelSystem.jobs.line.foot" components={{ b: <b /> }} values={{ tasks: tasksOut, seconds: Math.round(totalHumanSeconds) }} />
        {errCount > 0
          ? <span className="text-red-600">{t('levelSystem.jobs.line.footBlocked', { count: errCount })}</span>
          : <span className="text-emerald-600">{t('levelSystem.jobs.line.footOk')}</span>}
      </div>
    </div>
  )
}
