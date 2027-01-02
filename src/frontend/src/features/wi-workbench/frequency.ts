// 「這一句做幾次」（frequency）的規則與小計；純函式。上下限與後端 WiRowSaveIn／WiDraftContent 相同，資料庫存到小數三位。
export const MAX_FREQUENCY = 10_000

/** 次數能不能用：四捨五入到三位後大於 0、不超過上限、小數最多三位（資料庫只存三位，多的會被改掉）。 */
export const frequencyOk = (n: number): boolean => Math.round(n * 1000) > 0 && n <= MAX_FREQUENCY && Math.abs(n * 1000 - Math.round(n * 1000)) < 1e-6

/** 輸入框的文字 → 次數；空白或不是數字＝NaN（`frequencyOk` 會擋）。 */
export const parseFrequency = (text: string): number => (text.trim() === '' ? NaN : Number(text))

/** 次數不能用的列（第幾列，從 1 起）：存檔前先擋並說明，不送出。 */
export const badFrequencyRows = (rows: ReadonlyArray<{ freq: number }>): number[] =>
  rows.flatMap((r, i) => (frequencyOk(r.freq) ? [] : [i + 1]))

const round3 = (n: number) => Math.round(n * 1000) / 1000

/** 小計＝單次 × 次數；SIMO 標記的列為 0（ADR-020，與後端合計同一規則）。還沒算出工時、或次數是空白、0、負數＝null。
 *  不看輸入上限：超過 10000 的舊列是已存的資料，照乘才和後端、Excel 一致（存檔時才擋）。 */
export function subtotalTmu(tmu: number | null | undefined, freq: number, simoGroup: string | null | undefined): number | null {
  if (tmu == null || !(freq > 0 && Number.isFinite(freq))) return null
  return (simoGroup ?? '').trim() ? 0 : round3(Number(tmu) * freq)
}

/** 幾列的合計；有任何一列還沒有小計就不給數字（null）。 */
export const sumTmu = (xs: ReadonlyArray<number | null>): number | null =>
  (xs.some(x => x == null) ? null : round3(xs.reduce<number>((a, x) => a + x!, 0)))
