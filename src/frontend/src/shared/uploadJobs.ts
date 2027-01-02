// 進行中的 Excel 上傳記在 sessionStorage（每份工時表一筆）：切分頁或重新整理後還看得到進度。登出時清掉，下一位使用者看不到。
const PREFIX = 'ddm.workspace.upload.'

export const uploadJobKey = (wsId: string): string => `${PREFIX}${wsId}`

export function clearUploadJobs(): void {
  try {
    for (const k of Object.keys(sessionStorage)) if (k.startsWith(PREFIX)) sessionStorage.removeItem(k)
  } catch { /* 瀏覽器不給用 sessionStorage：本來就沒有東西可清 */ }
}
