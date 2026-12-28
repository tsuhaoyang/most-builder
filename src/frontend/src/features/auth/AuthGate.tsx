import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError, UNAUTHORIZED_EVENT } from '../../shared/api/client'
import { AUTH_ME_KEY, useAuthMe } from '../../shared/auth/useSession'
import { LoginPage } from './LoginPage'

/**
 * 登入閘（ADR-048）：`/auth/me` 401 → 登入頁。
 * 已進過 App 後遇到 401（session 過期）→ 登入頁蓋在 App 上方，App 狀態（工時表、步驟）保留；
 * 同一人重新登入後 query 重抓即回到原處。登出走 `logout()`（整頁重載）。
 * AUTH_DEV_USER／gateway 模式 `/auth/me` 直接 200，不會看到登入頁。
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { data: me, error, isLoading } = useAuthMe()
  const everAuthed = useRef(false)
  const [expired, setExpired] = useState(false)
  if (me) everAuthed.current = true

  useEffect(() => {
    const onUnauthorized = () => { setExpired(true); void qc.invalidateQueries({ queryKey: AUTH_ME_KEY }) }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [qc])

  useEffect(() => { if (me) setExpired(false) }, [me])

  if (isLoading) return <div className="p-6 text-sm text-slate-500">{t('auth.checking')}</div>
  const needLogin = error instanceof ApiError && (error.status === 401 || error.code === 'USER_NOT_PROVISIONED')
  if (needLogin && !everAuthed.current) return <LoginPage />
  return <>{children}{needLogin && <LoginPage expired={expired} />}</>
}
