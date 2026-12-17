import { describe, expect, it } from 'vitest'

import en from './en.json'
import { initialLocale } from './index'
import ru from './ru.json'

function keys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) =>
    keys(child, prefix ? `${prefix}.${key}` : key),
  )
}

describe('[stage0] словари', () => {
  it('RU и EN содержат одинаковые ключи — нет непереведённых строк', () => {
    expect(keys(en).sort()).toEqual(keys(ru).sort())
  })

  it.each([
    ['ru', ru],
    ['en', en],
  ])('в словаре %s нет пустых переводов', (_name, dict) => {
    const lookup = (key: string) =>
      key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], dict)
    expect(keys(dict).filter((key) => String(lookup(key)).trim() === '')).toEqual([])
  })

  it('язык по умолчанию — сохранённый, иначе браузера, иначе ru', () => {
    localStorage.setItem('verdict.locale', 'en')
    expect(initialLocale()).toBe('en')

    localStorage.setItem('verdict.locale', 'de')
    expect(['ru', 'en']).toContain(initialLocale())
  })
})
