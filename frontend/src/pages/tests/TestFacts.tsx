import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useMetrics } from '@/api/catalog'
import type { TestCard } from '@/api/tests'
import { Card, CardContent } from '@/components/ui/card'
import { formatDay } from '@/lib/days'

/** Что ассистент понял об идее: заполняет он, поправить можно в форме. */
export function TestFacts({ test }: { test: TestCard }) {
  const { t, i18n } = useTranslation()
  const metrics = useMetrics()
  const metric = metrics.data?.metrics?.find((item) => item.id === test.primary_metric_id)
  const facts = {
    change: test.change,
    hypothesis: test.hypothesis,
    metric: metric?.name ?? '',
    audience: test.audience,
    platform: t(`tests.platforms.${test.platform}`),
    plannedStart: test.planned_start ? formatDay(test.planned_start, i18n.language) : '',
  }
  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.facts.title')}</h2>
          {test.can_edit ? (
            <Link to={`/tests/${test.id}/form`} className="text-sm underline">
              {t('tests.facts.edit')}
            </Link>
          ) : null}
        </div>
        <dl className="space-y-2 text-sm" aria-label={t('tests.facts.title')}>
          {Object.entries(facts).map(([name, value]) => (
            <div key={name}>
              <dt className="text-xs text-muted-foreground">{t(`tests.facts.${name}`)}</dt>
              <dd className={value ? 'whitespace-pre-line' : 'text-muted-foreground'}>
                {value || t('tests.facts.unknown')}
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}
