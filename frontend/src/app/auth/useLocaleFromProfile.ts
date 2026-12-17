import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { useMe } from '@/api/auth'
import { type Locale, rememberLocale } from '@/i18n'

/**
 * Язык интерфейса — из профиля вошедшего (A7): он же язык писем, и человек
 * должен видеть одно и то же на любом устройстве.
 */
export function useLocaleFromProfile(): void {
  const { i18n } = useTranslation()
  const me = useMe()
  const locale = me.data?.locale

  useEffect(() => {
    if (!locale || locale === i18n.language) return
    void i18n.changeLanguage(locale)
    rememberLocale(locale as Locale)
  }, [locale, i18n])
}
