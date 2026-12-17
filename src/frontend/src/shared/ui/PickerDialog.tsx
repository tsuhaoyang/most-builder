// 點擊開啟的搜尋選擇視窗（Howard 2026-12-17：詞彙會很多，小下拉選單難用）。
// 觸發按鈕顯示目前選的值；按下開視窗：搜尋框（中文、英文都比對）、可捲動的大清單、最近用過的排前面、
// 鍵盤 ↑↓ 選、Enter 確定、Esc 關閉；找不到時（有 onCreate）可直接新增；可清除目前的選擇。
// - 焦點一直留在搜尋框（aria-activedescendant 指出作用中的項目），選項不可 Tab 聚焦；關閉後焦點回到觸發按鈕。
// - 注音／拼音組字中按 Enter、方向鍵、Esc 不動作（組字用的）。
// - Esc 在 window 捕獲階段攔下：只關這個視窗，不會連右側抽屜一起關（抽屜也在 window 上聽 Esc）。
// - 只在打開時才過濾與排序；正規化字串先算好，數千筆也不卡編輯器。
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

export interface PickerOption {
  id: string
  label: string
  /** 第二行（例：英文名） */
  sub?: string | null
  /** 標籤（例：候選） */
  tag?: string | null
}

const MAX_SHOWN = 200
const RECENT_MAX = 8
// 最近選過的（依清單分組，例：每一類詞彙各自一份）；只記在頁面記憶體，重新整理就清空
const recent = new Map<string, string[]>()
const collator = new Intl.Collator('zh-Hant')

function remember(group: string, id: string) {
  const list = (recent.get(group) ?? []).filter(x => x !== id)
  recent.set(group, [id, ...list].slice(0, RECENT_MAX))
}

function norm(s: string): string {
  return s.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
}

export function PickerDialog({ title, group, options, value, onPick, onCreate, placeholder, disabled, testId }: {
  title: string
  /** 最近用過的記錄分組 */
  group: string
  options: PickerOption[]
  value: string
  onPick: (id: string) => void
  onCreate?: (label: string) => void
  placeholder?: string
  disabled?: boolean
  testId?: string
}) {
  const { t } = useTranslation()
  const uid = useId()
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [active, setActive] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const cur = options.find(o => o.id === value)

  // 只在打開時建索引與排序
  const indexed = useMemo(() => (open ? options.map(o => ({ o, l: norm(o.label), s: o.sub ? norm(o.sub) : '' })) : []),
    [open, options])
  const shown = useMemo(() => {
    if (!open) return []
    const k = norm(q)
    const rec = recent.get(group) ?? []
    const hit = k ? indexed.filter(x => x.l.includes(k) || x.s.includes(k)) : indexed
    const keyed = hit.map(x => {
      const r = rec.indexOf(x.o.id)
      return { o: x.o, r: !k && r >= 0 ? r : RECENT_MAX, starts: k && (x.l.startsWith(k) || x.s.startsWith(k)) ? 0 : 1 }
    })
    keyed.sort((a, b) => a.r - b.r || a.starts - b.starts || collator.compare(a.o.label, b.o.label))
    return keyed.map(x => x.o)
  }, [open, indexed, q, group])
  const visible = shown.slice(0, MAX_SHOWN)
  const exact = open && indexed.some(x => x.l === norm(q) || x.s === norm(q))
  const canCreate = !!onCreate && !!q.trim() && !exact
  const at = Math.min(active, visible.length - 1)

  useEffect(() => { setActive(0) }, [q, open])
  useEffect(() => { if (open) inputRef.current?.focus() }, [open])
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${at}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [at])

  const close = () => { setOpen(false); setQ(''); setTimeout(() => triggerRef.current?.focus(), 0) }
  // 捕獲階段攔下 Esc：只關這個視窗，不傳到右側抽屜
  useEffect(() => {
    if (!open) return
    const onEsc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing) return
      e.stopPropagation()
      e.preventDefault()
      close()
    }
    window.addEventListener('keydown', onEsc, true)
    return () => window.removeEventListener('keydown', onEsc, true)
  }, [open])  // eslint-disable-line react-hooks/exhaustive-deps

  const pick = (id: string) => { remember(group, id); onPick(id); close() }
  const create = () => { onCreate!(q.trim()); close() }
  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return  // 注音／拼音組字中
    if (e.key === 'ArrowDown') { e.preventDefault(); if (visible.length) setActive(Math.min(at + 1, visible.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(Math.max(at - 1, 0)) }
    else if (e.key === 'Enter') {
      e.preventDefault()
      if (visible[at]) pick(visible[at].id)
      else if (canCreate) create()
    }
  }
  const optId = (i: number) => `${uid}-opt-${i}`

  return (
    <>
      <span className="flex w-full min-w-0 items-center gap-0.5">
        <button ref={triggerRef} type="button" disabled={disabled} data-testid={testId} title={cur ? cur.label : placeholder}
          aria-haspopup="dialog" onClick={() => setOpen(true)}
          className={`min-w-0 flex-1 truncate rounded border bg-white px-1 py-0.5 text-left text-sm hover:border-sky-400 disabled:opacity-50 ${cur ? '' : 'text-slate-400'}`}>
          {cur ? cur.label : (placeholder ?? t('picker.choose'))}
        </button>
        {cur && !disabled && (
          <button type="button" className="shrink-0 rounded px-0.5 text-xs text-slate-400 hover:text-slate-700"
            aria-label={t('picker.clear')} title={t('picker.clear')} data-testid={testId ? `${testId}-clear` : undefined}
            onClick={() => onPick('')}>✕</button>
        )}
      </span>
      {open && (
        <div className="fixed inset-0 z-[60] flex items-start justify-center bg-black/30 p-4 pt-[10vh]" role="dialog"
          aria-modal="true" aria-labelledby={`${uid}-title`} data-slot-modal="" data-testid="picker-dialog"
          onMouseDown={e => { if (e.target === e.currentTarget) close() }}>
          <div className="flex max-h-[75vh] w-full max-w-xl flex-col rounded-xl bg-white shadow-xl">
            <div className="flex items-center gap-2 border-b px-4 py-3">
              <h3 id={`${uid}-title`} className="flex-1 font-semibold">{title}</h3>
              <button type="button" tabIndex={-1} className="text-sm text-slate-500 hover:text-slate-800" onClick={close}
                data-testid="picker-close">{t('picker.close')}</button>
            </div>
            <div className="border-b px-4 py-2">
              <input ref={inputRef} className="w-full rounded border px-3 py-2 text-base" value={q}
                placeholder={t('picker.search')} aria-label={t('picker.search')} data-testid="picker-search" autoComplete="off"
                role="combobox" aria-expanded="true" aria-controls={`${uid}-list`} aria-autocomplete="list"
                aria-activedescendant={visible[at] ? optId(at) : undefined}
                onKeyDown={onKey} onChange={e => setQ(e.target.value)} />
              <div className="mt-1 text-xs text-slate-500" data-testid="picker-count">
                {t('picker.count', { shown: visible.length, total: shown.length })}
                {shown.length > MAX_SHOWN && ` ${t('picker.narrow')}`}
              </div>
              {canCreate && (
                <button type="button" tabIndex={-1} className="mt-1 text-sm text-blue-700 hover:underline"
                  data-testid="picker-create" onClick={create}>
                  {t('picker.create', { label: q.trim() })}
                </button>
              )}
            </div>
            <div ref={listRef} id={`${uid}-list`} className="min-h-0 flex-1 overflow-y-auto py-1" role="listbox" aria-label={title}>
              {visible.map((o, i) => (
                <div key={o.id} id={optId(i)} role="option" aria-selected={i === at} data-index={i} data-current={o.id === value}
                  data-testid="picker-option" onMouseEnter={() => setActive(i)} onMouseDown={e => e.preventDefault()}
                  onClick={() => pick(o.id)}
                  className={`flex cursor-pointer items-baseline gap-2 px-4 py-2 text-sm ${i === at ? 'bg-sky-50' : ''} ${o.id === value ? 'font-semibold' : ''}`}>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{o.label}</span>
                    {o.sub && <span className="block truncate text-xs text-slate-500">{o.sub}</span>}
                  </span>
                  {!q && (recent.get(group) ?? []).includes(o.id) && (
                    <span className="shrink-0 text-[10px] text-slate-400">{t('picker.recent')}</span>
                  )}
                  {o.tag && <span className="shrink-0 rounded bg-amber-50 px-1 text-[10px] text-amber-700">{o.tag}</span>}
                </div>
              ))}
              {!visible.length && !canCreate && <p className="px-4 py-3 text-sm text-slate-400">{t('picker.none')}</p>}
            </div>
            <div className="border-t px-4 py-2 text-xs text-slate-400">{t('picker.keys')}</div>
          </div>
        </div>
      )}
    </>
  )
}
