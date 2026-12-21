import { useTranslation } from 'react-i18next'

import type { Review } from '@/api/tests'

type Item = Review['attention'][number]

/**
 * «На что обратить внимание» (R2): правила считает сервер, текст — экран.
 * Один список для автора (S8b) и аналитика (S9): оба видят одно и то же.
 */
export function AttentionList({ items }: { items: Item[] }) {
  const { t } = useTranslation()
  if (items.length === 0) return null

  function text(item: Item): string {
    const { unit, metric_unit, tests, fields, findings, ...numbers } = item.details as Record<
      string,
      unknown
    >
    return t(`tests.attention.codes.${item.code}`, {
      ...numbers,
      fields: ((fields ?? []) as string[])
        .map((name) => t(`tests.plan.fields.${name}`, name))
        .join(', '),
      findings: ((findings ?? []) as string[])
        .map((code) => t(`tests.assignments.findings.${code}`, code))
        .join('; '),
      unit: unit ? t(`tests.plan.units.${String(unit)}`, String(unit)) : '',
      metricUnit: metric_unit ? t(`tests.plan.units.${String(metric_unit)}`, '') : '',
      tests: ((tests ?? []) as { name: string }[]).map((test) => test.name).join(', '),
    })
  }

  return (
    <section className="space-y-2 text-sm" aria-label={t('tests.attention.title')}>
      <h3 className="font-medium">{t('tests.attention.title')}</h3>
      <ul className="space-y-1">
        {items.map((item) => (
          <li key={item.code} className={item.level === 'blocker' ? 'text-destructive' : undefined}>
            {t(`tests.attention.levels.${item.level}`)}: {text(item)}
          </li>
        ))}
      </ul>
    </section>
  )
}
