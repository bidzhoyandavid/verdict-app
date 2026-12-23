export const GIB = 1024 ** 3

/** Число для человека: разряды по языку и не больше шести значащих цифр в дроби. */
export function formatNumber(value: number, locale: string): string {
  return new Intl.NumberFormat(
    locale,
    Number.isInteger(value) ? {} : { maximumSignificantDigits: 6 },
  ).format(value)
}

const UNITS = {
  ru: ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'],
  en: ['B', 'KB', 'MB', 'GB', 'TB'],
}

export function formatBytes(bytes: number, locale: string): string {
  const units = locale.startsWith('ru') ? UNITS.ru : UNITS.en
  let value = bytes
  let power = 0
  while (value >= 1024 && power < units.length - 1) {
    value /= 1024
    power += 1
  }
  const shown = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(value)
  return `${shown} ${units[power]}`
}
