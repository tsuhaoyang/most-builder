// 右側抽屜（ADR-041 §2.2，F3）：點列上的「編輯」從右側滑出，列表不動，關掉回到原位。
// 步驟 2 手填、步驟 4 草稿與工時表、步驟 5 工序關係共用這個外殼；內容由呼叫端給（分頁＋底部按鈕）。
// - 上一列／下一列直接切換，不必關掉（呼叫端負責「有未套用的修改時要不要先問」）。
// - Esc 關閉；不是 modal：背後的列表照常可捲動、可點選。
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

export interface DrawerTab { key: string; label: string; content: ReactNode }

export interface RowDrawerProps {
  title: string
  tabs: DrawerTab[]
  footer?: ReactNode
  onClose: () => void
  onPrev?: () => void
  onNext?: () => void
  /** 測試與樣式用 */
  testId?: string
}

export function RowDrawer({ title, tabs, footer, onClose, onPrev, onNext, testId = 'row-drawer' }: RowDrawerProps) {
  const { t } = useTranslation()
  const [tab, setTab] = useState(tabs[0]?.key ?? '')
  useEffect(() => {
    // 格位視窗（CycleEditor）開著時 Esc 只關它，不關抽屜；輸入法選字時的 Esc 不算
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.isComposing && !document.querySelector('[data-slot-modal]')) onClose()
    }
    // capture：一定比格位視窗先看到 Esc（視窗先關掉的話，這裡就看不出它開過，會連抽屜一起關）
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  const active = tabs.find(x => x.key === tab) ?? tabs[0]
  return (
    <aside role="dialog" aria-label={title} data-testid={testId}
      className="fixed right-0 top-0 z-40 flex h-full w-full max-w-2xl flex-col border-l bg-white shadow-2xl">
      <header className="flex items-center gap-2 border-b px-4 py-2">
        <h2 className="flex-1 truncate font-semibold" data-testid={`${testId}-title`}>{title}</h2>
        <button type="button" className="rounded border px-2 py-0.5 text-xs disabled:opacity-30" disabled={!onPrev}
          onClick={onPrev} data-testid={`${testId}-prev`}>{t('workbench.drawer.prev')}</button>
        <button type="button" className="rounded border px-2 py-0.5 text-xs disabled:opacity-30" disabled={!onNext}
          onClick={onNext} data-testid={`${testId}-next`}>{t('workbench.drawer.next')}</button>
        <button type="button" className="px-2 text-lg leading-none text-slate-400 hover:text-slate-600"
          aria-label={t('workbench.drawer.close')} onClick={onClose} data-testid={`${testId}-close`}>✕</button>
      </header>
      {tabs.length > 1 && (
        <nav className="flex gap-1 border-b px-4 pt-2" role="tablist">
          {tabs.map(x => (
            <button key={x.key} type="button" role="tab" aria-selected={x.key === active?.key}
              data-testid={`${testId}-tab-${x.key}`} onClick={() => setTab(x.key)}
              className={`rounded-t border border-b-0 px-3 py-1 text-sm ${x.key === active?.key ? 'bg-slate-800 text-white' : 'bg-white'}`}>
              {x.label}
            </button>
          ))}
        </nav>
      )}
      <div className="flex-1 overflow-y-auto p-4">{active?.content}</div>
      {footer && <footer className="flex items-center justify-end gap-2 border-t px-4 py-2">{footer}</footer>}
    </aside>
  )
}
