import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Sidebar } from './Sidebar'
import { LocaleSwitcher } from './LocaleSwitcher'
import { useQueryClient } from '@tanstack/react-query'
import type { Me } from '../../shared/auth/useMe'
import { logout, useAuthMe } from '../../shared/auth/useSession'

interface AppLayoutProps {
  activeTab: string
  onTabChange: (id: string) => void
  me?: Me
  children: ReactNode
}

/**
 * Global shell layout (UX spec §1).
 *
 * Structure:
 *   ┌──────────────────────────────────┐
 *   │ Header (fixed 50px, #304156)      │
 *   ├─────────┬────────────────────────┤
 *   │ Sidebar │ Main content           │
 *   │ 200/56px│ #f5f7fa, 16px padding  │
 *   └─────────┴────────────────────────┘
 *
 * Color tokens: sidebar-bg #304156 / page-bg #f5f7fa (spec §1.3)
 */
export function AppLayout({
  activeTab,
  onTabChange,
  me,
  children,
}: AppLayoutProps) {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { t } = useTranslation()
  const qc = useQueryClient()
  const { data: auth } = useAuthMe()
  const [signingOut, setSigningOut] = useState(false)
  const [signOutFailed, setSignOutFailed] = useState(false)
  async function signOut() {
    setSignOutFailed(false)
    setSigningOut(true)
    try { await logout(qc) } catch { setSignOutFailed(true) } finally { setSigningOut(false) }
  }

  return (
    <div
      className="flex flex-col overflow-hidden"
      style={{ height: '100vh' }}
    >
      {/* ── Header (50px, sidebar-bg colour) ── */}
      <header
        className="flex-shrink-0 flex items-center justify-between px-4 text-white z-30"
        style={{ height: '50px', backgroundColor: '#304156' }}
      >
        {/* Left: hamburger (mobile only) + app title */}
        <div className="flex items-center gap-2">
          {/* Hamburger — only visible on mobile (md:hidden) */}
          <button
            className="md:hidden text-white/70 hover:text-white p-1 leading-none text-lg"
            onClick={() => setMobileOpen(o => !o)}
            aria-label={t('header.toggleSidebarAria')}
          >
            ☰
          </button>
          <h1 className="font-semibold text-sm tracking-wide m-0 leading-none">{t('header.appTitle')}</h1>
        </div>

        {/* Right: language switcher + user info（ADR-039 U4：標頭不再有匯入按鈕） */}
        <div className="flex items-center gap-3">
          <LocaleSwitcher />
          <span className="text-xs text-white/70">
            {me?.employee_no ?? '…'}
            {me ? ` · ${me.roles.join(',') || 'viewer'}` : ''}
          </span>
          {auth?.session_login && (
            <button className="text-xs text-white/80 hover:text-white underline" onClick={() => void signOut()} disabled={signingOut}>
              {t('header.logout')}
            </button>
          )}
        </div>
      </header>
      {signOutFailed && (
        <div role="alert" data-testid="logout-failed" className="fixed top-14 right-4 z-50 flex items-center gap-3 rounded bg-red-600 px-4 py-2 text-sm text-white shadow-lg">
          {t('header.logoutFailed')}
          <button className="underline" onClick={() => setSignOutFailed(false)}>{t('header.logoutFailedClose')}</button>
        </div>
      )}

      {/* ── Body row: sidebar + main content ── */}
      <div className="flex flex-1 overflow-hidden">
        <Sidebar
          activeTab={activeTab}
          onTabChange={onTabChange}
          me={me}
          mobileOpen={mobileOpen}
          onMobileClose={() => setMobileOpen(false)}
        />

        {/* Main content area — page-bg #f5f7fa, 16px padding, scrollable */}
        <main
          className="flex-1 overflow-y-auto"
          style={{ backgroundColor: '#f5f7fa', padding: '16px' }}
        >
          {children}
        </main>
      </div>
    </div>
  )
}
