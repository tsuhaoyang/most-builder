// SKU 的工作站設置（ADR-041 §3.5 修訂）：版本制。設置在 DSX 調整、由 MOST「擷取目前設置」存成不可變的版本；
// 工時表固定用釘住的版本，SKU 出新版後由使用者決定要不要改用。歷史版本可以在 DSX 唯讀檢視。
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { resolveErrorMessage } from '../../../shared/i18n/errorMessage'
import {
  useCategories, useLayoutMutations, useLayouts, useWorksheetLayout, type LayoutSession, type LayoutVersion,
} from './api'
import { MsgLine, type Msg } from './messages'

export function LayoutBlock({ sku, ws, editable }: { sku: string; ws: string; editable: boolean }) {
  const { t, i18n } = useTranslation()
  const wl = useWorksheetLayout(ws)
  const versions = useLayouts(sku)
  const cats = useCategories()
  const m = useLayoutMutations(sku, ws)
  const [msg, setMsg] = useState<Msg>(null)
  const [session, setSession] = useState<LayoutSession | null>(null)
  const [showVersions, setShowVersions] = useState(false)
  const layout = wl.data?.layout ?? null
  const pinned = layout?.version
  const latestNo = useMemo(
    () => versions.data?.versions.find(v => v.id === wl.data?.latest_version_id)?.version_no, [versions.data, wl.data])
  const catName = (id: string) => {
    const c = cats.data?.find(x => x.id === id)
    return c ? (i18n.resolvedLanguage === 'en' ? c.name_en : c.name_zh) : id
  }
  const when = (v: LayoutVersion) => `${new Date(v.created_at).toLocaleString()}（${v.created_by}）`

  async function open(mode: 'edit' | 'view', layoutVersionId?: string) {
    setMsg(null)
    try {
      setSession(await m.open.mutateAsync({ mode, layout_version_id: layoutVersionId ?? null }))
    } catch (e) {
      setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) })
    }
  }
  async function capture() {
    if (!session) return
    setMsg(null)
    try {
      const r = await m.capture.mutateAsync(session.session_id)
      const no = r.detail.version.version_no
      const parts = [r.unchanged
        ? t('workbench.distance.layout.unchanged', { no })
        : t('workbench.distance.layout.captured', { no, zones: r.detail.zones.length })]
      if (!r.unchanged && (r.carried_assignments || r.dropped_assignments))
        parts.push(t('workbench.distance.layout.carried', { carried: r.carried_assignments, dropped: r.dropped_assignments }))
      if (!r.based_on_latest) parts.push(t('workbench.distance.layout.notLatestBase'))
      setMsg({ kind: !r.based_on_latest || r.dropped_assignments ? 'warn' : 'ok', text: parts.join(' ') })
      closeSession()
    } catch (e) {
      setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) })
    }
  }
  function closeSession() {
    const s = session
    setSession(null)
    if (s) void m.close.mutateAsync(s.session_id).catch(() => undefined)  // 失敗沒關係：DSX 的 session 會自己逾時
  }
  async function repin(id: string) {
    setMsg(null)
    try {
      const r = await m.repin.mutateAsync(id)
      setMsg({ kind: r.dropped_assignments ? 'warn' : 'ok', text: t('workbench.distance.layout.repinned', {
        no: r.layout.layout?.version.version_no ?? '', carried: r.carried_assignments, dropped: r.dropped_assignments }) })
    } catch (e) {
      setMsg({ kind: 'err', text: resolveErrorMessage(e, i18n) })
    }
  }

  return (
    <div className="space-y-2" data-testid="layout-block">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium text-sm">{t('workbench.distance.layout.title')}</h3>
        <span className="text-xs text-slate-500" data-testid="layout-version-label">
          {pinned ? t('workbench.distance.layout.pinned', { no: pinned.version_no, when: when(pinned), zones: pinned.zone_count })
            : t('workbench.distance.layout.none')}
        </span>
        <span className="ml-auto flex gap-2">
          {pinned && (
            <button type="button" className="text-xs px-2 py-1 border rounded disabled:opacity-40" data-testid="layout-open-view"
              disabled={m.open.isPending} onClick={() => void open('view', pinned.id)}>
              {t('workbench.distance.layout.view')}
            </button>
          )}
          {editable && (
            <button type="button" className="text-xs px-2 py-1 bg-sky-600 text-white rounded disabled:opacity-40" data-testid="layout-open-edit"
              disabled={m.open.isPending} onClick={() => void open('edit')}>
              {m.open.isPending ? t('workbench.distance.layout.opening') : t('workbench.distance.layout.adjust')}
            </button>
          )}
        </span>
      </div>
      <p className="text-xs text-slate-500">{t('workbench.distance.layout.hint')}</p>
      <MsgLine msg={msg} id="layout-msg" />
      {wl.data && !wl.data.is_latest && wl.data.latest_version_id && (
        <div className="text-xs rounded px-2 py-1 bg-amber-50 text-amber-800 flex items-center gap-2" data-testid="layout-latest-hint">
          <span>{t('workbench.distance.layout.newer', { no: latestNo ?? '' })}</span>
          {editable && (
            <button type="button" className="px-2 py-0.5 border border-amber-400 rounded disabled:opacity-40" data-testid="layout-repin"
              disabled={m.repin.isPending} onClick={() => void repin(wl.data!.latest_version_id!)}>
              {t('workbench.distance.layout.useLatest')}
            </button>
          )}
        </div>
      )}
      {pinned && (
        <p className="text-xs text-slate-600" data-testid="layout-operator">
          {pinned.operator
            ? t('workbench.distance.layout.operator', { x: pinned.operator.x, y: pinned.operator.y, z: pinned.operator.z, code: pinned.operator.code })
            : t('workbench.distance.layout.noOperator')}
        </p>
      )}
      <table className="text-sm w-full">
        <thead><tr className="text-left text-xs text-slate-500">
          <th>{t('workbench.distance.layout.name')}</th><th>{t('workbench.distance.layout.category')}</th>
          <th>{t('workbench.distance.layout.code')}</th><th>{t('workbench.distance.layout.center')}</th>
          <th>{t('workbench.distance.layout.objects')}</th></tr></thead>
        <tbody>
          {(layout?.zones ?? []).map(z => (
            <tr key={z.id} className="border-t" data-testid="zone-row">
              <td>{z.name}</td>
              <td>{catName(z.category_id)}</td>
              <td className="font-mono text-xs break-all">{z.dsx_zone_code}</td>
              <td className="text-xs">({z.center.x}, {z.center.y}, {z.center.z}) cm</td>
              <td className="text-xs text-slate-500">{z.dsx_objects.map(o => o.label_zh).join('、')}</td>
            </tr>
          ))}
          {!layout && <tr><td colSpan={5} className="text-xs text-slate-400 py-1">{t('workbench.distance.layout.empty')}</td></tr>}
        </tbody>
      </table>
      {(versions.data?.versions.length ?? 0) > 0 && (
        <div className="text-xs">
          <button type="button" className="underline text-slate-600" data-testid="layout-versions-toggle"
            aria-expanded={showVersions} onClick={() => setShowVersions(o => !o)}>
            {t('workbench.distance.layout.versions', { count: versions.data!.versions.length })}
          </button>
          {showVersions && (
            <ul className="mt-1 divide-y border rounded" data-testid="layout-versions">
              {versions.data!.versions.map(v => (
                <li key={v.id} className="px-2 py-1 flex items-center gap-2" data-testid="layout-version-row">
                  <span className="font-medium">{t('workbench.distance.layout.versionNo', { no: v.version_no })}</span>
                  <span className="text-slate-500 flex-1">{when(v)}・{t('workbench.distance.layout.zoneCount', { count: v.zone_count })}</span>
                  {v.id === pinned?.id && <span className="px-1 rounded bg-emerald-100 text-emerald-800" data-testid="layout-version-pinned">{t('workbench.distance.layout.inUse')}</span>}
                  <button type="button" className="px-2 py-0.5 border rounded" data-testid={`layout-view-${v.version_no}`}
                    disabled={m.open.isPending} onClick={() => void open('view', v.id)}>{t('workbench.distance.layout.view')}</button>
                  {editable && v.id !== pinned?.id && (
                    <button type="button" className="px-2 py-0.5 border rounded" data-testid={`layout-use-${v.version_no}`}
                      disabled={m.repin.isPending} onClick={() => void repin(v.id)}>{t('workbench.distance.layout.use')}</button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {session && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true">
          <div className="bg-white rounded-xl shadow-2xl w-full h-full max-w-6xl max-h-[92vh] flex flex-col" data-testid="layout-session-modal">
            <div className="flex items-center gap-2 px-4 py-2 border-b shrink-0">
              <h3 className="font-medium text-sm text-slate-700">
                {session.mode === 'edit' ? t('workbench.distance.layout.modalEdit') : t('workbench.distance.layout.modalView')}
              </h3>
              <span className="ml-auto flex gap-2">
                {session.mode === 'edit' && (
                  <button type="button" className="px-3 py-1 rounded bg-blue-600 text-white text-sm disabled:opacity-40" data-testid="layout-capture"
                    disabled={m.capture.isPending} onClick={() => void capture()}>
                    {m.capture.isPending ? t('workbench.distance.layout.capturing') : t('workbench.distance.layout.capture')}
                  </button>
                )}
                <button type="button" className="px-3 py-1 rounded border text-sm" data-testid="layout-session-close" onClick={closeSession}>
                  {t('workbench.distance.layout.close')}
                </button>
              </span>
            </div>
            <MsgLine msg={msg} id="layout-modal-msg" />
            {/* sandbox 同 DSX 3D 介面（DsxUiViewer）：只給 allow-scripts＋allow-same-origin。embed_url 已由後端確認和 DSX 同源 */}
            <iframe src={session.embed_url} className="flex-1 w-full border-0" title={t('workbench.distance.layout.modalEdit')}
              data-testid="layout-session-iframe" sandbox="allow-scripts allow-same-origin" allow="autoplay; fullscreen"
              referrerPolicy="no-referrer" />
          </div>
        </div>
      )}
    </div>
  )
}
