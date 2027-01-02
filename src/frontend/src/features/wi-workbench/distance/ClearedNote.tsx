import { useTranslation } from 'react-i18next'
import type { Distances } from '../cycle'

/** 標「無距離」清掉了哪些距離；沒有就不顯示。 */
export function ClearedNote({ cleared }: { cleared: Distances }) {
  const { t } = useTranslation()
  const items = Object.entries(cleared).flatMap(([slot, v]) => v.flatMap((cm, i) => (cm > 0
    ? [t(slot !== 'm3' && i === 1 ? 'workbench.drawer.clearedFoot' : 'workbench.drawer.clearedItem', { slot: t(`workbench.distance.slot.${slot as keyof Distances}`), cm: Math.round(cm * 10) / 10 })] : [])))
  if (!items.length) return null
  return <span className="block text-xs text-slate-600" data-testid="cleared-distance">
    {t('workbench.drawer.cleared', { list: items.join(t('workbench.drafts.listSep')) })}</span>
}
