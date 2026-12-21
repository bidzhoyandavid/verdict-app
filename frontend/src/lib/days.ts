/**
 * Даты теста — сутки по поясу компании, строкой `ГГГГ-ММ-ДД`. Считаем и
 * показываем их в UTC: пояс браузера сдвинул бы дату на день.
 */
const DAY_MS = 24 * 60 * 60 * 1000

function toDate(day: string): Date {
  return new Date(`${day}T00:00:00Z`)
}

export function formatDay(day: string, locale: string): string {
  return toDate(day).toLocaleDateString(locale, { dateStyle: 'long', timeZone: 'UTC' })
}

export function addDays(day: string, count: number): string {
  return new Date(toDate(day).getTime() + count * DAY_MS).toISOString().slice(0, 10)
}

export function daysBetween(from: string, to: string): number {
  return Math.round((toDate(to).getTime() - toDate(from).getTime()) / DAY_MS)
}

/**
 * День идущего теста: в день запуска идёт первый, дата остановки — уже не день
 * теста. Ход не убегает за срок, пока тест ждёт решения по изменению плана.
 */
export function dayOfTest(from: string, to: string, today: string) {
  const total = daysBetween(from, to)
  const current = Math.min(Math.max(daysBetween(from, today) + 1, 1), total)
  return { current, total }
}
