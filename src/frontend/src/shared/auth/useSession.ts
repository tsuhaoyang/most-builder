import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiGet, apiPost } from '../api/client'

/** `GET /api/v2/auth/me`（ADR-048）。`session_login`＝身分來自簡易登入 cookie（才顯示登出）。 */
export interface AuthMe { employee_no: string; roles: string[]; display_name: string | null; session_login: boolean }

export const AUTH_ME_KEY = ['auth-me'] as const

export const useAuthMe = () =>
  useQuery({ queryKey: AUTH_ME_KEY, queryFn: () => apiGet<AuthMe>('/api/v2/auth/me'), retry: false, staleTime: 60_000 })

export const useLogin = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (employee_no: string) => apiPost<AuthMe>('/api/v2/auth/login', { employee_no }),
    onSuccess: (me) => { qc.setQueryData(AUTH_ME_KEY, me); void qc.invalidateQueries({ predicate: q => q.queryKey[0] !== AUTH_ME_KEY[0] }) },
  })
}

/** 登出：清 cookie → 清 query cache → 重載（一併清掉記憶體裡的工時表情境，下一位使用者看不到）。 */
export async function logout(qc: { clear: () => void }): Promise<void> {
  try { await apiPost('/api/v2/auth/logout') } finally { qc.clear(); window.location.reload() }
}
