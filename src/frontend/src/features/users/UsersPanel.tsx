import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { useUsers, useUpsertUser, usePatchUser } from './api'
import { useMe, isAdmin } from '../../shared/auth/useMe'
import { resolveErrorMessage } from '../../shared/i18n/errorMessage'
import { ROLE_CHOICES, highestRole, rolesFor, type RoleChoice } from './rolePick'

export function UsersPanel() {
  const { t, i18n } = useTranslation()
  // 角色是單選（後端存陣列，viewer＝空陣列）；舊資料有多個角色時顯示最高的那個
  const roleLabel = (rs: string[]) => t(`users.roleName.${highestRole(rs)}`)
  const { data: me } = useMe()
  const qc = useQueryClient()
  const { data: users = [], isLoading, error } = useUsers()
  const upsert = useUpsertUser()
  const patch = usePatchUser()
  const [emp, setEmp] = useState(''); const [name, setName] = useState(''); const [newRole, setNewRole] = useState<RoleChoice>('analyst')
  const [msg, setMsg] = useState('')

  const admin = isAdmin(me)
  const refresh = () => qc.invalidateQueries({ queryKey: ['admin-users'] })
  const fail = (e: unknown) => setMsg(t('users.failed', { message: resolveErrorMessage(e, i18n) }))

  if (!admin) return <div className="bg-white rounded-xl border p-6 text-amber-600">{t('users.adminOnly', { employee: me?.employee_no, roles: roleLabel(me?.roles ?? []) })}</div>
  if (isLoading) return <div className="bg-white rounded-xl border p-6 text-slate-500">{t('users.loading')}</div>
  if (error) return <div className="bg-white rounded-xl border p-6 text-red-600">{t('users.loadFailed', { message: (error as Error).message })}</div>

  const setRole = (employee_no: string, role: RoleChoice) =>
    patch.mutate({ employee_no, body: { roles: rolesFor(role) } }, { onSuccess: () => { setMsg(''); refresh() }, onError: fail })
  const setActive = (employee_no: string, is_active: boolean) =>
    patch.mutate({ employee_no, body: { is_active } }, { onSuccess: () => { setMsg(''); refresh() }, onError: fail })
  const addUser = () => {
    if (!emp.trim()) return
    upsert.mutate({ employee_no: emp.trim(), display_name: name.trim() || undefined, roles: rolesFor(newRole) },
      { onSuccess: () => { setEmp(''); setName(''); setNewRole('analyst'); setMsg(t('users.saved')); refresh() }, onError: fail })
  }

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-xl border p-4">
        <h2 className="font-semibold mb-1">{t('users.heading')}</h2>
        <p className="text-xs text-slate-500">{t('users.description')}</p>
      </div>

      <div className="bg-white rounded-xl border p-4">
        <table className="w-full text-sm">
          <thead><tr className="bg-slate-100 text-left">
            <th className="p-1">{t('users.colEmployeeNo')}</th><th className="p-1">{t('users.colName')}</th><th className="p-1">{t('users.colRoles')}</th><th className="p-1">{t('users.colActive')}</th>
          </tr></thead>
          <tbody>
            {users.map(u => {
              const self = u.employee_no === me?.employee_no
              return (
                <tr key={u.employee_no} className={`border-t ${u.is_active ? '' : 'opacity-50'}`}>
                  <td className="p-1 font-medium">{u.employee_no}{self && <span className="ml-1 text-xs text-sky-600">{t('users.self')}</span>}</td>
                  <td className="p-1">{u.display_name}</td>
                  <td className="p-1">
                    <select className="border rounded px-1 py-0.5 text-sm" aria-label={`${t('users.colRoles')} ${u.employee_no}`}
                      value={highestRole(u.roles)} disabled={patch.isPending}
                      onChange={e => setRole(u.employee_no, e.target.value as RoleChoice)}>
                      {ROLE_CHOICES.map(r => <option key={r} value={r}>{t(`users.roleName.${r}`)}</option>)}
                    </select>
                  </td>
                  <td className="p-1">
                    <button className={`px-2 py-0.5 rounded text-xs ${u.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200'}`}
                      disabled={patch.isPending} onClick={() => setActive(u.employee_no, !u.is_active)}>
                      {u.is_active ? t('users.active') : t('users.inactive')}
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="bg-white rounded-xl border p-4">
        <h3 className="font-semibold text-sm mb-2">{t('users.formHeading')}</h3>
        <div className="flex flex-wrap items-end gap-2 text-sm">
          <label>{t('users.employeeNo')} <input className="border rounded px-2 py-1" value={emp} onChange={e => setEmp(e.target.value)} placeholder="IECxxxxxx" /></label>
          <label>{t('users.name')} <input className="border rounded px-2 py-1" value={name} onChange={e => setName(e.target.value)} placeholder={t('users.namePlaceholder')} /></label>
          <label>{t('users.roles')} <select className="border rounded px-2 py-1" value={newRole} onChange={e => setNewRole(e.target.value as RoleChoice)}>
            {ROLE_CHOICES.map(r => <option key={r} value={r}>{t(`users.roleName.${r}`)}</option>)}
          </select></label>
          <button disabled={!emp.trim() || upsert.isPending} onClick={addUser} className="px-3 py-1.5 bg-blue-600 text-white rounded disabled:opacity-40">{t('users.save')}</button>
          <span className="text-xs text-slate-500">{msg}</span>
        </div>
      </div>
    </div>
  )
}
