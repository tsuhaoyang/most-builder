// 首頁（ADR-039 D2）：我的草稿、待我核准（approver 以上）、最近編輯，點一筆直接打開工時表頁；另保留 MOST 字典總覽。
// 一切數據來自後端 API（前端只渲染，不計算 TMU）。
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useRuleSetVersions } from '../dictionary/api'
import { useCases, type CaseOut } from '../cases/api'
import { openWorksheet } from '../cases/open'
import { useMe, canPublish } from '../../shared/auth/useMe'
import type { WorksheetStep } from '../../shared/workspace'
import { useStatusLabel } from '../cases/status'

// ─── Shared bits ──────────────────────────────────────────────────────────────
// 狀態文字共用 `cases/status` 的 `useStatusLabel`（ADR-032 Phase A 第 4 批）；
// 這裡只留本卡自己的配色（多一個 `published`，案件那邊沒有這個狀態）。

const STATUS_BADGE: Record<string, string> = {
  draft: 'bg-amber-100 text-amber-800',
  approved: 'bg-emerald-100 text-emerald-800',
  retired: 'bg-slate-200 text-slate-600',
  published: 'bg-emerald-100 text-emerald-800',
}

function StatusBadge({ status }: { status: string }) {
  const statusLabel = useStatusLabel()
  return (
    <span className={`px-2 py-0.5 rounded text-xs font-medium ${STATUS_BADGE[status] ?? 'bg-slate-100 text-slate-600'}`}>
      {statusLabel(status)}
    </span>
  )
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="bg-white rounded-xl border p-4 flex flex-col gap-3 min-h-[140px]">
      <h3 className="text-sm font-semibold text-slate-700">{title}</h3>
      {children}
    </div>
  )
}

const Loading = () => {
  const { t } = useTranslation()
  return <p className="text-sm text-slate-400">{t('dashboard.loading')}</p>
}
const LoadError = ({ error }: { error: unknown }) => {
  const { t } = useTranslation()
  return <p className="text-sm text-red-600">{t('dashboard.loadFailed', { message: (error as Error).message })}</p>
}

// ─── Card 1: MOST 字典總覽 ────────────────────────────────────────────────────
// 「新工序表預設」＝後端 is_active 旗標（ADR-023 §3.5），不再由前端寫死版本 code。

function RuleSetCard() {
  const { t } = useTranslation()
  const { data, isLoading, error } = useRuleSetVersions()

  return (
    <Card title={t('dashboard.ruleSetCard')}>
      {isLoading ? (
        <Loading />
      ) : error ? (
        <LoadError error={error} />
      ) : !data?.length ? (
        <p className="text-sm text-slate-400">{t('dashboard.noRuleSet')}</p>
      ) : (
        <ul className="divide-y">
          {data.map((rs) => (
            <li key={rs.code} className="flex items-center gap-2 py-2">
              <div className="flex-1 min-w-0">
                <span className="block font-mono text-sm font-semibold text-sky-700 truncate">
                  {rs.code}
                </span>
                <span className="block text-xs text-slate-500 truncate">{rs.name_zh}</span>
              </div>
              {rs.is_active && (
                <span className="px-2 py-0.5 rounded text-xs font-medium bg-emerald-100 text-emerald-800 whitespace-nowrap">
                  {t('dashboard.ruleSetActive')}
                </span>
              )}
              <StatusBadge status={rs.status} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

// ─── 工時表清單卡（我的草稿／待我核准／最近編輯）─────────────────────────────

function WorksheetListCard({ title, testid, query, step, empty }: {
  title: string
  testid: string
  query: ReturnType<typeof useCases>
  /** 點一筆後打開的步驟（待我核准 → 步驟 6 審核發布） */
  step?: WorksheetStep
  empty: string
}) {
  const { t, i18n } = useTranslation()
  const items = query.data?.items ?? []
  const when = (c: CaseOut) => c.last_edited_at ?? c.approved_at ?? c.created_at
  return (
    <Card title={title}>
      <div data-testid={testid} className="flex flex-col gap-1">
        {query.isLoading ? <Loading /> : query.error ? <LoadError error={query.error} /> : !items.length ? (
          <p className="text-sm text-slate-400">{empty}</p>
        ) : (
          <ul className="divide-y">
            {items.slice(0, 6).map((c) => (
              <li key={c.worksheet_id}>
                <button type="button" onClick={() => openWorksheet(c, undefined, step)} data-testid={`${testid}-item`}
                  className="w-full flex flex-col gap-0.5 py-2 text-left hover:bg-slate-50 transition-colors rounded px-1">
                  <span className="flex items-center gap-2">
                    <span className="flex-1 text-sm text-slate-700 truncate">{c.process_name}</span>
                    <StatusBadge status={c.status} />
                  </span>
                  <span className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span>{t('cases.item.line', { line: c.model_label || t('cases.item.defaultLine') })}</span>
                    <span>{c.version_no}</span>
                    {(c.open_draft_count ?? 0) > 0 && <span className="text-sky-700">{t('cases.page.todoDrafts', { count: c.open_draft_count })}</span>}
                    {(c.unmarked_count ?? 0) > 0 && <span className="text-red-600">{t('cases.page.todoDistance', { count: c.unmarked_count })}</span>}
                    <span className="ml-auto text-slate-400">{new Date(when(c)).toLocaleDateString(i18n.language)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {(query.data?.total ?? 0) > 6 && (
          <button type="button" className="text-xs text-sky-700 underline self-start"
            onClick={() => window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'case' }))}>
            {t('dashboard.moreInList', { count: query.data!.total })}
          </button>
        )}
      </div>
    </Card>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

export function DashboardPage() {
  const { t } = useTranslation()
  const { data: me } = useMe()
  const approver = canPublish(me)
  const myDrafts = useCases({ status: 'draft', mine: true, order: 'edited', limit: 20 })
  const pending = useCases({ status: 'draft', order: 'edited', limit: 20, enabled: approver })
  const recent = useCases({ order: 'edited', limit: 6 })

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-semibold text-slate-800">{t('dashboard.heading')}</h2>
        <button type="button" data-testid="home-new-worksheet"
          onClick={() => window.dispatchEvent(new CustomEvent('ddm:switch-tab', { detail: 'case' }))}
          className="ml-auto px-3 py-1.5 bg-blue-600 text-white rounded text-sm hover:bg-blue-700">
          {t('dashboard.goList')}
        </button>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        <WorksheetListCard title={t('dashboard.myDrafts')} testid="home-my-drafts" query={myDrafts} empty={t('dashboard.noMyDrafts')} />
        {approver && (
          <WorksheetListCard title={t('dashboard.pendingApproval')} testid="home-pending" query={pending} step={6}
            empty={t('dashboard.noPending')} />
        )}
        <WorksheetListCard title={t('dashboard.recentEdits')} testid="home-recent" query={recent} empty={t('dashboard.noCases')} />
        <RuleSetCard />
      </div>
    </div>
  )
}
