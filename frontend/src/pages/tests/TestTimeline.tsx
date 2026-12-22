import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

import { type TimelineEvent, useTimeline } from '@/api/history'
import { useMemberName } from '@/api/org'
import { Card, CardContent } from '@/components/ui/card'

/**
 * H1 на S17: всё, что было с тестом, по порядку — версии плана, одобрения и
 * возвраты с комментариями, каждый прогон анализа с итогом и выполненными
 * запросами, решения. Прежние прогоны (до возврата вывода) видны здесь, а не
 * только последний, по которому решали.
 */
export function TestTimeline({ testId }: { testId: string }) {
  const { t } = useTranslation()
  const timeline = useTimeline(testId)

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.timeline.title')}</h2>
        {!timeline.data ? (
          <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
        ) : (
          <ol className="space-y-3 border-l pl-4" aria-label={t('tests.timeline.title')}>
            {timeline.data.map((event) => (
              <Event key={`${event.kind}-${event.id}`} event={event} />
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  )
}

function Event({ event }: { event: TimelineEvent }) {
  const { t, i18n } = useTranslation()
  const nameOf = useMemberName()
  const name = event.actor_id ? nameOf(event.actor_id) : t('tests.timeline.system')

  return (
    <li className="space-y-1 text-sm">
      <p>
        <span className="font-medium">{title(event, name, t)}</span>
        <span className="text-muted-foreground">
          {` · ${new Date(event.at).toLocaleString(i18n.language)}`}
        </span>
      </p>
      {event.comment ? (
        <p className="whitespace-pre-line text-muted-foreground">{event.comment}</p>
      ) : null}
      {event.reason ? (
        <p className="whitespace-pre-line text-muted-foreground">{event.reason}</p>
      ) : null}
      {event.request ? <p className="text-muted-foreground">«{event.request}»</p> : null}
      {event.queries.length > 0 ? (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground">
            {t('tests.timeline.queries', { count: event.queries.length })}
          </summary>
          {event.queries.map((query) => (
            <pre
              key={query.id}
              className="mt-1 overflow-x-auto rounded bg-muted p-2 text-xs whitespace-pre-wrap"
            >
              {query.sql}
            </pre>
          ))}
        </details>
      ) : null}
    </li>
  )
}

function title(event: TimelineEvent, name: string, t: TFunction): string {
  switch (event.kind) {
    case 'plan_version':
      return t('tests.timeline.version', { number: event.plan_version, name })
    case 'approval':
      return t(`tests.history.${event.approval_kind}.${event.approval_decision}`, { name })
    case 'analysis': {
      const what = t(`tests.timeline.${event.purpose === 'check' ? 'check' : 'analysis'}`, { name })
      const status = t(`tests.analysis.statuses.${event.status}`)
      const verdict = event.verdict ? ` · ${t(`tests.analysis.verdicts.${event.verdict}`)}` : ''
      return `${what} · ${status}${verdict}`
    }
    case 'decision':
      return t(`tests.decision.made.${event.decision}`, { name })
  }
}
