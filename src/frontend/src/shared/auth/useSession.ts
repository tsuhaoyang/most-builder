import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, apiGet, apiPost } from '../api/client'
import { confirmLeave, startLeaving } from '../leaveGuard'
import { clearUploadJobs } from '../uploadJobs'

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

/** 登出。有沒存檔的修改先問，按取消就什麼都不送，回 false（cookie 還在，可以繼續存檔）。
 * 送出失敗（後端回錯、斷線）：丟出錯誤、不重載，登入與畫面上的修改都保留，由呼叫端說明。
 * 成功：清掉上傳進度與 query cache 再重載（記憶體裡的工時表情境一併清掉，下一位使用者看不到）。 */
export async function logout(qc: { clear: () => void }): Promise<boolean> {
  if (!confirmLeave()) return false
  try { await apiPost('/api/v2/auth/logout') } catch (e) {
    if (!(e instanceof ApiError && e.status === 401)) throw e  // 401＝登入早就失效，已經是登出狀態，照成功處理
  }
  clearUploadJobs()
  qc.clear()
  startLeaving()  // 已經問過，重載時不再讓瀏覽器問第二次；只在真的要重載前才設
  window.location.reload()
  return true
}
