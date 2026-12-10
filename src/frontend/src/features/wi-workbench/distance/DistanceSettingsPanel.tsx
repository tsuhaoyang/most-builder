// 距離與身體動作（B）的設定（建模政策；ADR-038 D7、ADR-040 D3）。
// 工時表頁與 MOST 字典頁共用。admin 可發布新版本，只影響之後新建的工時表。
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import { useDistanceMutations, useDistanceSettings } from './api'

type Field = 'reach_foot_threshold_cm' | 'person_z' | 'body_height_cm' | 'bend_below_cm' | 'overhead_above_cm'
const FIELDS: Field[] = ['reach_foot_threshold_cm', 'person_z', 'body_height_cm', 'bend_below_cm', 'overhead_above_cm']
// 與後端 DistanceSettingsIn 的範圍一致（越界在輸入時就看得出來，不必等 422）
const RANGE: Record<Field, [number, number]> = {
  reach_foot_threshold_cm: [0.1, 300], person_z: [-300, 300], body_height_cm: [100.1, 230],
  bend_below_cm: [0, 200], overhead_above_cm: [0.1, 300],
}

export function DistanceSettingsPanel({ admin, framed = false }: { admin: boolean; framed?: boolean }) {
  const { t, i18n } = useTranslation()
  const s = useDistanceSettings()
  const m = useDistanceMutations('')
  const [edit, setEdit] = useState<Partial<Record<Field, string>>>({})
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  // 形狀不對（例：舊環境沒有這個端點）就不顯示，不讓整頁壞掉
  if (!s.data || !Array.isArray(s.data.person_offset_cm)) return null
  const d = s.data
  const current: Record<Field, number> = {
    reach_foot_threshold_cm: d.reach_foot_threshold_cm,
    person_z: d.person_offset_cm[2],
    body_height_cm: d.body_height_cm ?? 170,
    bend_below_cm: d.bend_below_cm ?? 50,
    overhead_above_cm: d.overhead_above_cm ?? 150,
  }
  const val = (f: Field) => (edit[f] ? Number(edit[f]) : current[f])
  const dirty = FIELDS.some((f) => edit[f])

  async function publish() {
    if (!window.confirm(t('workbench.distance.settings.confirm'))) return
    setMsg(null)
    try {
      const off = [...d.person_offset_cm]
      off[2] = val('person_z')
      await m.publishSettings.mutateAsync({
        reach_foot_threshold_cm: val('reach_foot_threshold_cm'), person_offset_cm: off,
        body_height_cm: val('body_height_cm'), bend_below_cm: val('bend_below_cm'), overhead_above_cm: val('overhead_above_cm'),
      })
      setEdit({})
      setMsg({ ok: true, text: t('workbench.distance.settings.published') })
    } catch (e) {
      setMsg({ ok: false, text: resolveErrorMessage(e, i18n) })
    }
  }

  return (
    <div className={`text-xs text-slate-600 space-y-2 ${framed ? 'bg-white rounded-xl border p-4' : ''}`} data-testid="distance-settings">
      <div className="flex flex-wrap items-baseline gap-2">
        <h3 className="font-medium text-sm text-slate-800">{t('workbench.distance.settings.title')}</h3>
        <span className="text-slate-400">{t('workbench.distance.settings.version', { version: d.version_no })}</span>
        <span className="text-slate-400">{t('workbench.distance.settings.onlyNew')}</span>
      </div>
      <table className="text-xs">
        <tbody>
          {FIELDS.map((f) => (
            <tr key={f}>
              <td className="pr-3 py-0.5 text-slate-500">{t(`workbench.distance.settings.field.${f}`)}</td>
              <td className="pr-2 font-medium" data-testid={`settings-current-${f}`}>{current[f]} cm</td>
              {admin && (
                <td>
                  <input className="border rounded px-1 w-20" type="number" step="0.1" min={RANGE[f][0]} max={RANGE[f][1]}
                    placeholder={String(current[f])} value={edit[f] ?? ''} data-testid={`settings-${f}`}
                    onChange={(e) => setEdit({ ...edit, [f]: e.target.value })} />
                </td>
              )}
              <td className="pl-2 text-slate-400">{t(`workbench.distance.settings.hint.${f}`)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {admin && (
        <button type="button" className="px-2 py-0.5 border rounded disabled:opacity-40" data-testid="settings-publish"
          disabled={m.publishSettings.isPending || !dirty} onClick={publish}>
          {t('workbench.distance.settings.publish')}
        </button>
      )}
      {msg && <div role="status" data-testid="settings-msg" className={msg.ok ? 'text-emerald-700' : 'text-red-600'}>{msg.text}</div>}
    </div>
  )
}
