import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from './App'
import { AuthGate } from './features/auth/AuthGate'
import './shared/i18n/i18n' // 必須在 App 渲染前初始化（ADR-032 D3.2：首屏讀 localStorage 快取）
import './index.css'

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 },
  // 離線時送出就直接失敗並顯示原因；預設會停在「處理中」等連線，恢復後才偷偷送出
  mutations: { networkMode: 'always' } } })

// DEV-only 測試掛勾（ADR-035 WP12 E2E）：僅 dev build 暴露 store，正式 build（import.meta.env.DEV=false）不掛。
if (import.meta.env.DEV) {
  void (async () => {
    const [{ useWorkspace }, ws, lv] = await Promise.all([
      import('./shared/workspace'),
      import('./features/wi-workbench/store'),
      import('./features/level-system/store'),
    ])
    ;(window as unknown as Record<string, unknown>).__ddmTest = {
      workspace: useWorkspace,
      wiStore: ws.useWiStore,
      levelStore: lv.useLevelStore,
    }
  })()
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <AuthGate><App /></AuthGate>
    </QueryClientProvider>
  </React.StrictMode>,
)
