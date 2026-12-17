import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'

import { useLogout, useMe } from '@/api/auth'
import { Button } from '@/components/ui/button'

/** Меню профиля в подвале бокового меню: кто вошёл, профиль и выход. */
export function ProfileMenu() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const me = useMe()
  const logout = useLogout()

  if (!me.data) return null

  async function signOut(everywhere: boolean) {
    await logout.mutateAsync(everywhere)
    void navigate('/login', { replace: true })
  }

  return (
    <div className="space-y-2">
      <Link
        to="/profile"
        className="block rounded-lg px-1 py-0.5 text-sm hover:bg-muted focus-visible:ring-3 focus-visible:ring-sidebar-ring/50 focus-visible:outline-none"
      >
        <span className="block font-medium text-sidebar-foreground">{me.data.name}</span>
        <span className="block text-xs text-muted-foreground">{t(`roles.${me.data.role}`)}</span>
      </Link>
      <div className="flex gap-1">
        <Button variant="outline" size="xs" onClick={() => void signOut(false)}>
          {t('profile.logout')}
        </Button>
        <Button variant="ghost" size="xs" onClick={() => void signOut(true)}>
          {t('profile.logoutAll')}
        </Button>
      </div>
    </div>
  )
}
