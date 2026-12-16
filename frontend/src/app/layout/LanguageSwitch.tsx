import { useTranslation } from 'react-i18next'

import { useMe, useUpdateProfile } from '@/api/auth'
import { LOCALES, type Locale, rememberLocale } from '@/i18n'
import { cn } from 'cn'

export function LanguageSwitch() {
  const { t, i18n } = useTranslation()
  const me = useMe()
  const update = useUpdateProfile()

  function choose(locale: Locale) {
    void i18n.changeLanguage(locale)
    rememberLocale(locale)
    // У вошедшего язык живёт в профиле (A7): он же язык писем и других устройств.
    if (me.data) update.mutate({ locale })
  }

  return (
    <fieldset className="flex gap-1">
      <legend className="sr-only">{t('language.label')}</legend>
      {LOCALES.map((locale) => {
        const active = i18n.language === locale
        return (
          <button
            key={locale}
            type="button"
            lang={locale}
            aria-pressed={active}
            title={t(`language.${locale}`)}
            onClick={() => choose(locale)}
            className={cn(
              'rounded-md px-2 py-1 text-xs font-medium uppercase transition-colors',
              'focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none',
              active
                ? 'bg-sidebar-accent text-sidebar-accent-foreground'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground',
            )}
          >
            {locale}
          </button>
        )
      })}
    </fieldset>
  )
}
