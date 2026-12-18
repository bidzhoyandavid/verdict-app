import { useTranslation } from 'react-i18next'

import { type Run, type TestCard, useDevTask, useRun } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Card, CardContent } from '@/components/ui/card'
import { daysBetween, formatDay } from '@/lib/days'

import { ApprovedPlan } from './ApprovedPlan'
import { DevTaskPanel } from './DevTaskPanel'

/**
 * S10. Тест идёт или уже остановлен. Промежуточных результатов здесь нет
 * намеренно: по ним тест останавливают раньше срока и ошибаются.
 */
export function RunPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const run = useRun(test.id)
  const task = useDevTask(test.id)

  if (!run.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const pending = run.data.changes.some((change) => change.status === 'pending')

  return (
    <div className="space-y-6 p-6">
      <div>
        <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
        <p className="text-sm text-muted-foreground">{t(`tests.statuses.${test.status}`)}</p>
      </div>

      {run.data.decision_overdue ? (
        <Alert>{t('tests.run.decisionOverdue')}</Alert>
      ) : pending ? (
        <Alert tone="info">{t('tests.run.changePending')}</Alert>
      ) : null}
      {test.status === 'analysis_due' ? (
        <Alert tone="info">{t('tests.run.analysisDue')}</Alert>
      ) : null}

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="space-y-4">
          <Dates run={run.data} running={test.status === 'running'} />
          {task.data && task.data.revision > 0 ? (
            <DevTaskPanel test={test} task={task.data} edits={{}} onEdits={() => undefined} />
          ) : null}
        </div>
        <div className="space-y-4">
          <ApprovedPlan test={test} />
        </div>
      </div>
    </div>
  )
}

function Dates({ run, running }: { run: Run; running: boolean }) {
  const { t, i18n } = useTranslation()
  const day = (value: string | null) => (value ? formatDay(value, i18n.language) : '—')
  const rows: [string, string][] = [
    [t('tests.run.startedOn'), day(run.started_on)],
    [t('tests.run.plannedStop'), day(run.planned_stop)],
  ]
  if (run.stopped_at && run.stop_reason) {
    const stopped = new Date(run.stopped_at)
    rows.push(
      [
        t('tests.run.stoppedOn'),
        stopped.toLocaleDateString(i18n.language, { dateStyle: 'long', timeZone: run.timezone }),
      ],
      [t('tests.run.reason'), t(`tests.run.reasons.${run.stop_reason}`)],
      [t('tests.run.details'), run.stop_details],
    )
  }

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.run.dates')}</h2>
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          {rows.map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="whitespace-pre-wrap">{value}</dd>
            </div>
          ))}
        </dl>
        {running && run.started_on && run.planned_stop ? (
          <>
            <Progress from={run.started_on} to={run.planned_stop} today={run.today} />
            <Alert tone="info">{t('tests.run.noPeeking')}</Alert>
          </>
        ) : null}
      </CardContent>
    </Card>
  )
}

/** В день запуска идёт первый день; дата остановки — уже не день теста. */
function Progress({ from, to, today }: { from: string; to: string; today: string }) {
  const { t } = useTranslation()
  const total = daysBetween(from, to)
  const current = Math.min(Math.max(daysBetween(from, today) + 1, 1), total)
  const label = t('tests.run.progress', { current, total })

  return (
    <div className="space-y-1.5">
      <p className="text-sm">{label}</p>
      <progress
        aria-label={label}
        max={total}
        value={current}
        className="h-2 w-full accent-primary"
      />
    </div>
  )
}
