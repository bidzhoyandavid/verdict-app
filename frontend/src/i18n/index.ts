import { createInstance, type i18n } from 'i18next'
import { initReactI18next } from 'react-i18next'

import en from './en.json'
import ru from './ru.json'

export const LOCALES = ['ru', 'en'] as const
export type Locale = (typeof LOCALES)[number]

const STORAGE_KEY = 'verdict.locale'
const DEFAULT_LOCALE: Locale = 'ru'

export const resources = { ru: { translation: ru }, en: { translation: en } } as const

function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (LOCALES as readonly string[]).includes(value)
}

/** Язык до входа: сохранённый выбор, затем язык браузера. С этапа 1 — язык из профиля. */
export function initialLocale(): Locale {
  const saved = globalThis.localStorage?.getItem(STORAGE_KEY)
  if (isLocale(saved)) return saved
  const browser = globalThis.navigator?.language?.slice(0, 2)
  return isLocale(browser) ? browser : DEFAULT_LOCALE
}

export function rememberLocale(locale: Locale): void {
  globalThis.localStorage?.setItem(STORAGE_KEY, locale)
  document.documentElement.lang = locale
}

/** Отдельный экземпляр, а не глобальный i18next: тесты создают свой на каждый рендер. */
export function createI18n(locale: Locale = initialLocale()): i18n {
  const instance = createInstance()
  void instance.use(initReactI18next).init({
    resources,
    lng: locale,
    fallbackLng: DEFAULT_LOCALE,
    interpolation: { escapeValue: false },
    initAsync: false,
  })
  document.documentElement.lang = locale
  return instance
}
