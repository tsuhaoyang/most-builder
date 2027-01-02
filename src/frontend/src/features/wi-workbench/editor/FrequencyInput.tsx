import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { frequencyOk, MAX_FREQUENCY, parseFrequency } from '../frequency'

/** 「這一句做幾次」輸入框：小數可以；0、負數、不是數字就說明，不自動改成 1（值照樣往上交，由套用／儲存擋下）。 */
export function FrequencyInput({ value, onChange, disabled, className, testId }: {
  value: number; onChange: (n: number) => void; disabled?: boolean; className: string; testId: string
}) {
  const { t } = useTranslation()
  const [text, setText] = useState(Number.isFinite(value) ? String(value) : '')
  // 值從別處改了（採用建議、重新載入、換列）才換掉正在打的文字
  useEffect(() => { setText(s => (Object.is(parseFrequency(s), value) ? s : Number.isFinite(value) ? String(value) : '')) }, [value])
  const bad = !frequencyOk(value)
  return (
    <span className="inline-flex flex-col">
      <input type="number" step="any" className={`${className} ${bad ? 'border-red-500' : ''}`} value={text} disabled={disabled}
        data-testid={testId} aria-invalid={bad} onChange={e => { setText(e.target.value); onChange(parseFrequency(e.target.value)) }} />
      {bad && <span role="alert" className="max-w-[10rem] text-xs font-normal text-red-600" data-testid={`${testId}-error`}>
        {t('workbench.frequencyInvalid', { max: MAX_FREQUENCY })}</span>}
    </span>
  )
}
