// 唯一 API 入口：注入 dev 身分 header、統一錯誤。後端權威（前端不自算）。
const DEV_USER = (import.meta as any).env?.VITE_DEV_USER ?? 'IEC141289'

// ADR-048：簡易登入的 cookie 認證，狀態改變請求須帶自訂 header（CSRF 防護）；其他模式無害。
const CSRF = { 'X-Requested-With': 'ddm' }

function buildHeaders(json = true): Record<string, string> {
  const h: Record<string, string> = { 'X-Username': DEV_USER, ...CSRF }
  if (json) h['Content-Type'] = 'application/json'
  return h
}

/**
 * 後端錯誤。`detail` 保留原始結構供呼叫端判別錯誤碼
 * （如 ADR-023 的 CERTIFIED_IMMUTABLE / RULE_SET_FROZEN）。
 */
export class ApiError extends Error {
  constructor(public status: number, public detail: unknown, message: string) {
    super(message)
    this.name = 'ApiError'
  }

  /** 後端結構化錯誤碼（`{code, message}` 或 DomainError `{error:{code}}`）。 */
  get code(): string | null {
    const d = this.detail as any
    if (d && typeof d === 'object' && typeof d.code === 'string') return d.code
    return null
  }

  /** 給人看的訊息：結構化錯誤取 message，不吐原始 JSON。 */
  get humanMessage(): string {
    const d = this.detail as any
    if (typeof d === 'string') return d
    if (d && typeof d === 'object' && typeof d.message === 'string') return d.message
    return this.message
  }
}

/** 任何 API 回 401（登入失效）或 403 USER_NOT_PROVISIONED（登入後被移除開通）→ 通知 AuthGate 顯示登入頁（`/api/v2/auth/*` 自己的回應除外）。 */
export const UNAUTHORIZED_EVENT = 'ddm:unauthorized'

async function toError(r: Response): Promise<Error> {
  let d: any = null
  try { d = await r.json() } catch { /* ignore */ }
  const code = d?.error?.code
  if ((r.status === 401 || (r.status === 403 && code === 'USER_NOT_PROVISIONED')) && !new URL(r.url, window.location.href).pathname.startsWith('/api/v2/auth/')) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
  }
  // DomainError 信封：{ error: { code, message, detail } }；HTTPException：{ detail }
  const detail = d?.error ?? d?.detail ?? null
  const text = detail === null
    ? r.statusText
    : typeof detail === 'string'
      ? detail
      : typeof detail?.message === 'string'
        ? detail.message
        : JSON.stringify(detail)
  return new ApiError(r.status, detail, `${r.status} ${text}`)
}

export async function apiGet<T>(path: string): Promise<T> {
  const r = await fetch(path, { headers: buildHeaders(false) })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, { method: 'POST', headers: buildHeaders(), body: body ? JSON.stringify(body) : undefined })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}

export async function apiPut<T>(path: string, body?: unknown, opts?: { keepalive?: boolean }): Promise<T> {
  const r = await fetch(path, { method: 'PUT', headers: buildHeaders(), body: body ? JSON.stringify(body) : undefined, keepalive: opts?.keepalive })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}

export async function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, { method: 'PATCH', headers: buildHeaders(), body: body ? JSON.stringify(body) : undefined })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}

// 檔案上傳：用 FormData，不可設 Content-Type（瀏覽器自帶 boundary）
export async function apiUpload<T>(path: string, form: FormData): Promise<T> {
  const r = await fetch(path, { method: 'POST', headers: { 'X-Username': DEV_USER, ...CSRF }, body: form })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}

export async function apiDelete(path: string): Promise<void> {
  const r = await fetch(path, { method: 'DELETE', headers: buildHeaders(false) })
  if (!r.ok) throw await toError(r)
}

// DELETE 且需要回應 body（如 motion-modules row 級刪除回新版本 detail）
export async function apiDeleteJson<T>(path: string): Promise<T> {
  const r = await fetch(path, { method: 'DELETE', headers: buildHeaders(false) })
  if (!r.ok) throw await toError(r)
  return r.json() as Promise<T>
}
