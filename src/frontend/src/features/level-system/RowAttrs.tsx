// ADR-046：選取一個動作時，右欄下半的「這個動作的設定」。
// 離線、固定站、通用動作角色、機台要不要顧、動作類型等都在 levelMap（LB 標記層），隨整份工時表存檔；
// 它們與「線」是兩條存檔路徑（見 PrecedencePage.doSave）。
import { useState } from 'react'
import { Trans, useTranslation } from 'react-i18next'
import { useLevelStore } from './store'
import { usePrecedenceStore } from './precedenceStore'
import { blankCell } from './logic'
import { removeFromGroup, leavingHints } from './precedenceLogic'
import { useWiStore } from '../wi-workbench/store'
import type { LbReport, LbReportRow } from './api'

const GENERAL_ROLES = ['take_unit', 'scanner', 'transport'] as const

/** 同一個 group、同一個 atomic group 的動作離線狀態要一致（後端 E_OFFLINE_INCONSISTENT），所以一起翻。 */
function sameStationIds(id: string): string[] {
  const { groupOf, atomicOf } = usePrecedenceStore.getState().model
  const g = groupOf[id]; const a = atomicOf[id]
  const out = new Set([id])
  for (const x of Object.keys(groupOf)) if (g && groupOf[x] === g) out.add(x)
  for (const x of Object.keys(atomicOf)) if (a && atomicOf[x] === a) out.add(x)
  return [...out]
}

export function RowAttrs({ id, report, editable }: { id: string; report: LbReport | null; editable: boolean }) {
  const { t } = useTranslation()
  const m = useLevelStore(s => s.levelMap[id])
  const patchCell = useLevelStore(s => s.patchCell)
  const setStationPin = useLevelStore(s => s.setStationPin)
  const rr: LbReportRow | undefined = report?.rows.find(r => r.wi_row_id === id)
  const offline = !!m?.offline

  const tracked = usePrecedenceStore.getState().editAttrs  // 設定變更與線、group 同一個復原堆疊（沒變就不記）
  const endSession = usePrecedenceStore.getState().endAttrsSession
  const toggleOffline = (on: boolean) => tracked(() => sameStationIds(id).forEach(x => patchCell(x, { offline: on })))

  return (
    <div className="rounded border border-slate-200 p-2 space-y-2" data-testid="row-attrs">
      <div className="text-xs font-semibold text-slate-700">{t('levelSystem.prec.panel.attrs')}</div>
      <div className="text-[11px] text-slate-400">{t('levelSystem.prec.panel.attrsNote')}</div>
      <label className="flex items-start gap-2 rounded border border-slate-200 p-2">
        <input data-testid="attr-offline" type="checkbox" className="mt-0.5" checked={offline} disabled={!editable}
          onChange={e => toggleOffline(e.target.checked)} />
        <div className="flex-1">
          <div className="text-xs"><Trans i18nKey="levelSystem.jobs.q.offline" components={{ b: <b /> }} /></div>
          <div className="text-[11px] text-slate-400">{t('levelSystem.jobs.q.offlineHint')}</div>
        </div>
      </label>
      <div className="rounded border border-slate-200 p-2">
        <div className="text-xs"><Trans i18nKey="levelSystem.jobs.q.pin" components={{ b: <b /> }} /></div>
        <div className="text-[11px] text-slate-400">{t('levelSystem.jobs.q.pinHint')}</div>
        <input data-testid="attr-pin" type="number" min={1} className="mt-1 border rounded w-16 px-1 text-xs"
          placeholder={t('levelSystem.jobs.q.pinPlaceholder')} value={m?.stationPin ?? ''} disabled={!editable}
          onBlur={endSession}
          onChange={e => tracked(() => setStationPin(id, e.target.value === '' ? '' : Math.max(1, parseInt(e.target.value, 10) || 1)), `pin:${id}`)} />
      </div>
      {editable && <SingleStepPanel id={id} rr={rr} />}
    </div>
  )
}

function SingleStepPanel({ id, rr }: { id: string; rr: LbReportRow | undefined }) {
  const { t } = useTranslation()
  const m = useLevelStore(s => s.levelMap[id] ?? blankCell(0))
  const patchCell = useLevelStore(s => s.patchCell)
  const toggleMergeLock = useLevelStore(s => s.toggleMergeLock)
  const toggleGeneral = useLevelStore(s => s.toggleGeneral)
  const setGeneralRole = useLevelStore(s => s.setGeneralRole)
  const setActionType = useLevelStore(s => s.setActionType)
  const setMachineUnattended = useLevelStore(s => s.setMachineUnattended)
  const isCmMachine = (rr?.x_seconds ?? 0) >= 1
  const currentRole = m.isGeneral ? (m.generalRole || '') : ''
  const tracked = usePrecedenceStore.getState().editAttrs
  const endSession = usePrecedenceStore.getState().endAttrsSession

  return (
    <div className="space-y-2">
      <div>
        <div className="text-xs"><Trans i18nKey="levelSystem.jobs.general.q" components={{ b: <b /> }} /></div>
        <div className="text-[11px] text-slate-400">{t('levelSystem.jobs.general.hint')}</div>
        <select data-testid="drawer-general-select" className="mt-1 border rounded px-1 py-0.5 text-xs" value={currentRole}
          onChange={e => {
            const role = e.target.value
            const apply = () => {
              if (role && !m.isGeneral) toggleGeneral(id)
              if (!role && m.isGeneral) toggleGeneral(id)
              if (role) setGeneralRole(id, role)
            }
            const ps = usePrecedenceStore.getState()
            // 通用動作不屬於任何 group（後端 E_GENERAL_IN_GROUP）：先問，確認才移出 group；
            // 移出與標記放在同一筆復原，Ctrl+Z 一次還原 group 與「通用」
            if (role && ps.model.groupOf[id]) {
              if (!window.confirm(t('levelSystem.prec.generalConfirm'))) return
              ps.edit(pm => removeFromGroup(pm, [id]), useWiStore.getState().rows.map(r => r.id), leavingHints(ps.model, ps.layout, [id]), apply)
              return
            }
            tracked(apply)
          }}>
          <option value="">{t('levelSystem.jobs.general.no')}</option>
          {GENERAL_ROLES.map(role => <option key={role} value={role}>{t(`levelSystem.roles.${role}` as const)}</option>)}
        </select>
      </div>
      <Collapsible title={t('levelSystem.jobs.adv.title')}>
        <label className="flex items-center gap-2 text-[11px] text-slate-600">
          <input type="checkbox" checked={!!m.mergeLock} onChange={() => tracked(() => toggleMergeLock(id))} />
          {t('levelSystem.jobs.adv.mergeLock')}
        </label>
        <div className="flex items-center gap-2 mt-1">
          <label className="text-[11px] text-slate-600">{t('levelSystem.jobs.adv.coefficient')}</label>
          <input type="number" step="0.1" className="border rounded w-16 px-1 text-xs" value={m.coefficient ?? 1}
            onBlur={endSession}
            onChange={e => tracked(() => patchCell(id, { coefficient: Number(e.target.value) || 1 }), `coef:${id}`)} />
        </div>
        <div className="flex items-center gap-2 mt-1">
          <label className="text-[11px] text-slate-600">{t('levelSystem.jobs.adv.actionType')}</label>
          <input className="border rounded w-28 px-1 text-xs" value={m.actionType ?? ''}
            onBlur={endSession}
            onChange={e => tracked(() => setActionType(id, e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_')), `atype:${id}`)} />
        </div>
        {isCmMachine && (
          <div className="mt-1">
            <label className="text-[11px] text-slate-600 block">{t('levelSystem.jobs.adv.machineAttendance')}</label>
            <select data-testid="drawer-machine-select" className="border rounded px-1 py-0.5 text-xs mt-0.5"
              value={m.machineUnattended === null || m.machineUnattended === undefined ? '' : m.machineUnattended ? 'unattended' : 'attended'}
              onChange={e => tracked(() => setMachineUnattended(id, e.target.value === '' ? null : e.target.value === 'unattended'))}>
              <option value="">{t('levelSystem.jobs.adv.machineUnknown')}</option>
              <option value="attended">{t('levelSystem.jobs.adv.machineAttendedOpt')}</option>
              <option value="unattended">{t('levelSystem.jobs.adv.machineUnattendedOpt')}</option>
            </select>
          </div>
        )}
      </Collapsible>
    </div>
  )
}

function Collapsible({ title, children }: { title: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded border border-slate-200">
      <button className="w-full text-left px-2 py-1 text-[11px] text-slate-600 flex items-center gap-1" onClick={() => setOpen(o => !o)}>
        <span>{open ? '▾' : '▸'}</span>{title}
      </button>
      {open && <div className="px-2 pb-2">{children}</div>}
    </div>
  )
}
