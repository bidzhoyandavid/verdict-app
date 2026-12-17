import { useTranslation } from 'react-i18next'
import { Navigate, Outlet, useLocation } from 'react-router'

import { useMe } from '@/api/auth'

/**
 * Пускает дальше только вошедшего. Пока `/me` не ответил, экран не рисуется:
 * иначе при перезагрузке страницы вошедшего на миг показывалась бы форма входа.
 */
export function RequireAuth() {
  const { t } = useTranslation()
  const location = useLocation()
  const me = useMe()

  if (me.isPending) {
    return (
      <output className="flex h-dvh items-center justify-center text-sm text-muted-foreground">
        {t('common.loading')}
      </output>
    )
  }
  if (!me.data) {
    // Куда человек шёл — вернём туда после входа.
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  }
  return <Outlet />
}
