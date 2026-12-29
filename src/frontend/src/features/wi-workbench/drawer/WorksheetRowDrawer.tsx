// 已寫入工時表的列的右側抽屜（ADR-041 §2.2，F4c）：在抽屜裡改一列，「套用」只改畫面上的表（未存檔），
// 跟表上直接修改一樣要按「儲存」才落盤；TMU 由後端單一引擎算（試算＋存檔時重算）。
// 內容：交錯句型列（含 MI 語句、使用手、頻率、基礎／有效 TMU、CT）、同動於（SIMO）、作業名稱、距離狀態。
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useActiveRuleSet } from '../../../shared/api/useActiveRuleSet'
import { TMU_SEC } from '../../../shared/config'
import { useRuleSetOptions, useVocab } from '../api'
import { buildPayload, defaultCycle, payloadToState, type CycleState } from '../cycle'
import { canMarkNoDistance, sameCycle } from '../drafts/logic'
import { CycleEditor } from '../editor/CycleEditor'
import { useWiStore, type Row } from '../store'
import { RowDrawer } from './RowDrawer'
import { SourceText } from './SourceText'
import { RowHistory } from './RowHistory'

type DistanceChoice = '' | 'manual' | 'not_applicable' | 'confirmed'

function stateOf(r: Row): CycleState {
  const loaded = payloadToState((r.payload ?? {}) as Record<string, unknown>)
  return { ...loaded, handCode: r.handCode, freq: r.freq, simoGroup: r.simoGroup, nv: { ...loaded.nv, ...r.nv } }
}

export interface WorksheetRowDrawerProps {
  worksheetId: string
  order: string[]
  rowId: string
  editable: boolean
  onNavigate: (id: string) => void
  onClose: () => void
  /** 有沒有未套用的修改（從表上點別列「編輯」時，呼叫端據此先問） */
  onDirtyChange?: (dirty: boolean) => void
}

export function WorksheetRowDrawer({ worksheetId, order, rowId, editable, onNavigate, onClose, onDirtyChange }: WorksheetRowDrawerProps) {
  const { t } = useTranslation()
  const active = useActiveRuleSet()
  const { data: opts } = useRuleSetOptions(active.data?.code)
  const { data: vocab = [] } = useVocab()
  const rows = useWiStore(s => s.rows)
  const updateRows = useWiStore(s => s.updateRows)
  const row = rows.find(r => r.id === rowId) ?? null

  const [cur, setCur] = useState<CycleState>(defaultCycle())
  const [wiGroup, setWiGroup] = useState('')
  const [distance, setDistance] = useState<DistanceChoice>('')
  const [tmu, setTmu] = useState<number | null>(null)
  const [baseline, setBaseline] = useState<string | null>(null)
  const [loadedId, setLoadedId] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const snapshot = (c: CycleState, g: string, d: DistanceChoice, code: string) =>
    JSON.stringify({ p: buildPayload(c, code), h: c.handCode, f: c.freq, s: c.simoGroup, nv: c.nv, g, d })

  useEffect(() => {
    if (!row || !opts || loadedId === row.id) return
    const s = stateOf(row)
    const d = (row.distanceStatus ?? '') as DistanceChoice
    setCur(s)
    setWiGroup(row.wiGroup ?? '')
    setDistance(d)
    setTmu(null)
    setBaseline(snapshot(s, row.wiGroup ?? '', d, opts.code))
    setMsg(null)
    setLoadedId(row.id)
  }, [row, opts, loadedId])

  const noDistanceOk = canMarkNoDistance({ seq: cur.seq, to: cur.nv.to })
  const dirty = !!opts && baseline !== null && snapshot(cur, wiGroup, distance, opts.code) !== baseline
  useEffect(() => { onDirtyChange?.(dirty) }, [dirty, onDirtyChange])
  // 格位一改，舊的試算就不算數：等這次的結果回來才能套用（防抖期間不會用到上一次的 TMU）
  const payloadKey = opts ? JSON.stringify(buildPayload(cur, opts.code)) : ''
  useEffect(() => { setTmu(null) }, [payloadKey])
  const cycleChanged = !!row && !!opts && !sameCycle(buildPayload(cur, opts.code), row.payload)
  const live = useMemo(() => order.filter(id => id === rowId || rows.some(r => r.id === id)), [order, rows, rowId])
  const idx = live.indexOf(rowId)
  const ask = () => !dirty || window.confirm(t('workbench.drawer.discardConfirm'))
  const go = (id?: string) => { if (id && ask()) onNavigate(id) }
  const close = () => { if (ask()) onClose() }

  function apply() {
    if (!row || !opts || (tmu == null && cycleChanged)) return
    const payload = buildPayload(cur, opts.code)
    // 影響敘述的內容（格位、手、頻率、物件與位置）改了：舊的敘述不再對應，存檔時後端重建
    const narrChanged = cycleChanged || cur.handCode !== row.handCode || cur.freq !== row.freq
      || JSON.stringify(cur.nv) !== JSON.stringify(row.nv)
    const distanceChanged = (row.distanceStatus ?? '') !== distance
    updateRows(r => (r.id !== row.id ? r : {
      ...r,
      seq: cur.seq, handCode: cur.handCode, freq: cur.freq, simoGroup: cur.simoGroup, nv: { ...cur.nv },
      wiGroup: wiGroup.trim() || null,
      payload,
      ...(tmu != null ? { tmu, seconds: tmu * cur.freq * TMU_SEC } : {}),
      ...(narrChanged ? { narr: '', narrEn: null } : {}),
      ...(distanceChanged ? { distanceStatus: (distance || null) as Row['distanceStatus'], distanceStatusChanged: true } : {}),
    }))
    setBaseline(snapshot(cur, wiGroup, distance, opts.code))
    setMsg(t('workbench.drawer.appliedUnsaved'))
  }

  const title = t('workbench.drawer.titleRow', { n: idx >= 0 ? idx + 1 : '?' })
  if (!row || !opts) {
    return <RowDrawer title={title} onClose={onClose} tabs={[{ key: 'content', label: t('workbench.drawer.tabContent'),
      content: <p className="text-sm text-slate-500" data-testid={row ? undefined : 'drawer-gone'}>
        {row ? t('workbench.drawer.loading') : t('workbench.drawer.goneRow')}</p> }]} />
  }
  const content = (
    <div className="space-y-3">
      <SourceText text={row.sourceText} rowNo={row.sourceRowNo} />
      <CycleEditor cur={cur} setCur={setCur} opts={opts} vocab={vocab} editable={editable} onTmu={v => setTmu(v)} />
      <div className="flex flex-wrap items-center gap-3 border-t pt-2 text-sm">
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.simoLabel')}</span>
          <input className="w-20 rounded border px-1 py-0.5" value={cur.simoGroup} disabled={!editable}
            data-testid="drawer-simo" onChange={e => setCur(c => ({ ...c, simoGroup: e.target.value }))}
            placeholder={t('workbench.wiEditor.simoPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.wiEditor.jobLabel')}</span>
          <input className="w-48 rounded border px-1 py-0.5" value={wiGroup} maxLength={200} disabled={!editable}
            data-testid="drawer-wi-group" onChange={e => setWiGroup(e.target.value)}
            placeholder={t('workbench.wiEditor.jobPlaceholder')} />
        </label>
        <label className="flex items-center gap-1">
          <span className="text-slate-500">{t('workbench.drawer.distance')}</span>
          <select className="rounded border px-1 py-0.5" value={distance} disabled={!editable}
            data-testid="drawer-distance" onChange={e => setDistance(e.target.value as DistanceChoice)}>
            <option value="">{t('workbench.drawer.distanceNone')}</option>
            {(row.distanceStatus ?? '') === 'confirmed' && <option value="confirmed">{t('workbench.drawer.distanceConfirmed')}</option>}
            <option value="manual">{t('workbench.drawer.distanceManual')}</option>
            <option value="not_applicable" disabled={!noDistanceOk} title={t('workbench.drawer.distanceNotApplicableTitle')}
              data-testid="drawer-distance-na">{t('workbench.drawer.distanceNotApplicable')}</option>
          </select>
        </label>
        {!noDistanceOk && distance === 'not_applicable'
          && <p role="alert" className="basis-full text-xs text-red-600" data-testid="drawer-no-distance-invalid">{t('workbench.drawer.noDistanceInvalid')}</p>}
        {!noDistanceOk && distance !== 'not_applicable'
          && <p className="basis-full text-xs text-amber-800" data-testid="drawer-no-distance-blocked">{t('workbench.drawer.noDistanceBlocked')}</p>}
      </div>
      {msg && <p role="status" data-testid="drawer-msg" className="text-xs text-amber-700">{msg}</p>}
    </div>
  )
  return (
    <RowDrawer
      title={title}
      onClose={close}
      onPrev={idx > 0 ? () => go(live[idx - 1]) : undefined}
      onNext={idx >= 0 && idx < live.length - 1 ? () => go(live[idx + 1]) : undefined}
      tabs={[
        { key: 'content', label: t('workbench.drawer.tabContent'), content },
        { key: 'history', label: t('workbench.drawer.tabHistory'), content: <RowHistory worksheetId={worksheetId} rowId={row.id} /> },
      ]}
      footer={<>
        <button type="button" className="rounded border px-3 py-1.5 text-sm" onClick={close} data-testid="drawer-cancel">
          {t('workbench.drawer.cancel')}</button>
        <button type="button" className="rounded bg-blue-600 px-3 py-1.5 text-sm text-white disabled:opacity-40"
          disabled={!editable || !dirty || (tmu == null && cycleChanged)} onClick={apply} data-testid="drawer-apply">{t('workbench.drawer.apply')}</button>
      </>}
    />
  )
}
