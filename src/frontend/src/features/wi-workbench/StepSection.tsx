// 步驟內的可收合分區（Howard 2026-12-17：步驟 4 要分類、可收合，不要一直往下滑）。
// 預設：有待處理的事（attention）就展開，沒有就收合；之後有新的待處理事項會自動再展開，但不會自動收起使用者打開的分區。
// 使用者展開或收合過的分區，切步驟再回來維持原狀（記在這個模組裡，重新整理頁面才重設）。
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

const remembered = new Map<string, boolean>()

export function StepSection({ id, scope, title, hint, count, attention, countable = true, defaultOpen, children }: {
  id: string
  /** 記住展開狀態的範圍（工時表 id）：不同工時表互不影響 */
  scope: string
  title: string
  /** 一句話說明這一區要做什麼 */
  hint?: string
  /** 標題旁的待處理數（0 不顯示） */
  count?: number
  /** 這一區現在有要人處理的事 */
  attention: boolean
  /** 這一區有沒有「待處理」的概念（沒有的區不顯示「沒有待處理」） */
  countable?: boolean
  /** 沒有待處理時是否也預設展開 */
  defaultOpen?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation()
  const key = `${scope}:${id}`
  // 有待處理就一定展開；沒有時才用使用者上次的選擇（只記使用者按過的，不記系統預設）
  const [open, setOpen] = useState<boolean>(() => attention || (remembered.get(key) ?? !!defaultOpen))
  const toggle = () => setOpen(o => { remembered.set(key, !o); return !o })
  const prev = useRef(attention)
  useEffect(() => {
    if (attention && !prev.current) setOpen(true)
    prev.current = attention
  }, [attention])
  return (
    <section className="rounded-xl border bg-white" data-testid={`section-${id}`} data-open={open ? 'true' : 'false'}>
      <button type="button" onClick={toggle} aria-expanded={open} aria-controls={`section-${id}-body`}
        data-testid={`section-${id}-toggle`} className="flex w-full items-center gap-2 px-4 py-2.5 text-left">
        <span className="text-slate-400" aria-hidden="true">{open ? '▾' : '▸'}</span>
        <span className="font-semibold">{title}</span>
        {!!count && count > 0 && (
          <span className="rounded-full bg-amber-100 px-1.5 text-xs text-amber-800" data-testid={`section-${id}-count`}
            aria-label={t('cases.section.countAria', { count })}>{count}</span>
        )}
        {attention === false && countable && <span className="text-xs text-emerald-600">{t('cases.section.noTodo')}</span>}
      </button>
      {/* 收起時只隱藏、不卸載：表上的篩選、勾選與距離建議的勾選不會因收合而消失 */}
      <div id={`section-${id}-body`} role="region" aria-label={title} hidden={!open} className="space-y-3 border-t p-3">
        {hint && <p className="text-xs text-slate-500">{hint}</p>}
        {children}
      </div>
    </section>
  )
}
