import { useTranslation } from 'react-i18next'

import type { PlanChange } from '@/api/tests'

/** Числа предрасчёта, ради которых смотрят правку; остальные — на самом плане. */
const ESTIMATE_SHOWN = new Set([
  'mde_absolute',
  'sample_per_group',
  'sample_total',
  'days',
  'duration_mde_relative',
])

/** Число для человека: шести значащих цифр хватает и доле, и выручке. */
export function shortNumber(value: number): string {
  return String(Number(value.toPrecision(6)))
}

/** Относительный эффект — доля; людям привычнее проценты. */
export function percent(value: number, locale: string): string {
  return new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 2 }).format(value)
}

/** «Поле — было — стало» (S9b-3). Список считает сервер, экран только называет поля. */
export function ChangeTable({ changes }: { changes: PlanChange[] }) {
  const { t, i18n } = useTranslation()

  function value(change: PlanChange, found: unknown): string {
    if (found === null || found === undefined || found === '') return '—'
    if (change.field === 'duration_mde_relative' && typeof found === 'number')
      return percent(found, i18n.language)
    if (change.field === 'randomization_unit')
      return t(`tests.plan.units.${String(found)}`, String(found))
    if (typeof found === 'number') return shortNumber(found)
    if (Array.isArray(found)) return found.join(', ')
    return String(found)
  }

  const rows = changes.filter(
    (change) => change.group !== 'estimate' || ESTIMATE_SHOWN.has(change.field),
  )

  return (
    <table className="w-full text-left text-sm">
      <thead className="text-xs text-muted-foreground">
        <tr>
          <th className="py-1 pr-3 font-medium">{t('tests.changes.field')}</th>
          <th className="py-1 pr-3 font-medium">{t('tests.changes.before')}</th>
          <th className="py-1 font-medium">{t('tests.changes.after')}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((change) => {
          const names = change.group === 'estimate' ? 'estimateFields' : 'fields'
          // Идентификатор метрики или запроса человеку ничего не скажет.
          const isLink = /_ids?$/.test(change.field)
          return (
            <tr key={`${change.group}.${change.field}`} className="border-t align-top">
              <th scope="row" className="py-1 pr-3 font-normal">
                {t(`tests.plan.${names}.${change.field}`, change.field)}
              </th>
              {isLink ? (
                <td colSpan={2} className="py-1">
                  {t('tests.changes.replaced')}
                </td>
              ) : (
                <>
                  <td className="py-1 pr-3 text-muted-foreground">
                    {value(change, change.before)}
                  </td>
                  <td className="py-1">{value(change, change.after)}</td>
                </>
              )}
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
