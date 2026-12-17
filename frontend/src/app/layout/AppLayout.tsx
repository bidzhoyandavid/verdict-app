import { useTranslation } from 'react-i18next'
import { Outlet } from 'react-router'

import { useLocaleFromProfile } from '@/app/auth/useLocaleFromProfile'

import { Sidebar } from './Sidebar'

export function AppLayout() {
  const { t } = useTranslation()
  useLocaleFromProfile()
  return (
    <div className="flex h-dvh">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2"
      >
        {t('app.skipToContent')}
      </a>
      <Sidebar />
      <main id="main" className="flex-1 overflow-y-auto">
        <Outlet />
      </main>
    </div>
  )
}
