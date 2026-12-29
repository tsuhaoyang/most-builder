import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLogin } from '../../shared/auth/useSession'
import { ApiError } from '../../shared/api/client'

/** 簡易登入頁（ADR-048）：只輸入員工編號，沒有密碼；員編須已由管理者開通。 */
export function LoginPage({ expired = false }: { expired?: boolean }) {
  const { t } = useTranslation()
  const login = useLogin()
  const [emp, setEmp] = useState('')
  const err = login.error
  const errText = !err ? '' : err instanceof ApiError && err.status === 429 ? t('auth.tooMany')
    : err instanceof ApiError && err.status === 401 ? t('auth.notProvisioned')
    : t('auth.failed', { message: (err as Error).message })
  const submit = () => { if (emp.trim()) login.mutate(emp.trim()) }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center" style={{ backgroundColor: '#f5f7fa' }} data-testid="login-page">
      <form className="bg-white rounded-xl border p-6 w-80 space-y-3" onSubmit={e => { e.preventDefault(); submit() }}>
        <h1 className="font-semibold text-lg m-0">{t('auth.title')}</h1>
        <p className="text-sm text-slate-500 m-0">{t('auth.hint')}</p>
        {expired && !err && <p className="text-xs text-amber-600 m-0">{t('auth.sessionExpired')}</p>}
        <label className="block text-sm">
          {t('auth.employeeNo')}
          <input className="mt-1 w-full border rounded px-2 py-1" value={emp} autoFocus autoComplete="username"
            onChange={e => setEmp(e.target.value)} placeholder="IECxxxxxx" />
        </label>
        <button type="submit" disabled={!emp.trim() || login.isPending} data-testid="login-submit"
          title={emp.trim() ? undefined : t('auth.employeeRequired')}
          className="w-full px-3 py-1.5 bg-blue-600 text-white rounded disabled:opacity-40">
          {login.isPending ? t('auth.loggingIn') : t('auth.login')}
        </button>
        {!emp.trim() && <p className="text-xs text-slate-500 m-0" data-testid="login-hint-empty">{t('auth.employeeRequired')}</p>}
        {errText && <p role="alert" className="text-sm text-red-600 m-0">{errText}</p>}
      </form>
    </div>
  )
}
