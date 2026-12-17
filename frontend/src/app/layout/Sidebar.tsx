import { cn } from 'cn'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'

import { MAIN_SECTIONS, SETTINGS_SECTIONS, type Section } from '@/app/routes'

import { LanguageSwitch } from './LanguageSwitch'
import { ProfileMenu } from './ProfileMenu'
import { SystemStatus } from './SystemStatus'

function NavItem({ section }: { section: Section }) {
  const { t } = useTranslation()
  const Icon = section.icon
  return (
    <li>
      <NavLink
        to={section.path}
        className={({ isActive }) =>
          cn(
            'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors',
            'focus-visible:ring-3 focus-visible:ring-sidebar-ring/50 focus-visible:outline-none',
            isActive
              ? 'bg-sidebar-accent font-medium text-sidebar-accent-foreground'
              : 'text-sidebar-foreground hover:bg-muted',
          )
        }
      >
        <Icon aria-hidden className="size-4 shrink-0" />
        {t(`nav.${section.titleKey}`)}
      </NavLink>
    </li>
  )
}

export function Sidebar() {
  const { t } = useTranslation()
  return (
    <aside className="flex w-60 shrink-0 flex-col border-r border-sidebar-border bg-sidebar">
      <div className="px-5 pt-5 pb-4 font-heading text-xl font-semibold text-sidebar-foreground">
        {t('app.name')}
      </div>

      <nav aria-label={t('nav.label')} className="flex-1 space-y-6 overflow-y-auto px-3">
        <ul className="space-y-0.5">
          {MAIN_SECTIONS.map((section) => (
            <NavItem key={section.path} section={section} />
          ))}
        </ul>
        <div>
          <h2 className="px-2.5 pb-1.5 text-xs font-medium text-muted-foreground">
            {t('nav.settings')}
          </h2>
          <ul className="space-y-0.5">
            {SETTINGS_SECTIONS.map((section) => (
              <NavItem key={section.path} section={section} />
            ))}
          </ul>
        </div>
      </nav>

      <div className="space-y-3 border-t border-sidebar-border px-5 py-4">
        <ProfileMenu />
        <LanguageSwitch />
        <SystemStatus />
      </div>
    </aside>
  )
}
