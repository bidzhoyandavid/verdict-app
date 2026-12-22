import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { type Run, type TestCard, useDevTask, useRun } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { dayOfTest, formatDay } from '@/lib/days'

import { StartPanel } from './AnalysisPage'
import { ApprovedPlan } from './ApprovedPlan'
import { ChangeRequests } from './ChangeRequests'
import { DevTaskPanel } from './DevTaskPanel'
import { ChangeDatesDialog, StopDialog } from './RunDialogs'

/**
 * S10. Тест идёт или уже остановлен. Промежуточных результатов здесь нет
 * намеренно: по ним тест останавливают раньше срока и ошибаются.
 */
export function RunPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const run = useRun(test.id)
  const task = useDevTask(test.id)
  const [dialog, setDialog] = useState<'dates' | 'stop' | null>(null)
  const canAnalyse = usePermission('analysis.run')

  if (!run.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const pending = run.data.changes.some((change) => change.status === 'pending')
  // Менять и останавливать можно только идущий тест; остановленный ждёт анализа.
  const manage = run.data.can_manage && test.status === 'running'
  const close = (open: boolean) => setDialog(open ? dialog : null)

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
          <p className="text-sm text-muted-foreground">{t(`tests.statuses.${test.status}`)}</p>
        </div>
        {manage ? (
          <div className="flex flex-wrap gap-2">
            {/* Вторую просьбу сервер не примет, пока не решена первая. */}
            <Button variant="outline" disabled={pending} onClick={() => setDialog('dates')}>
              {t('tests.dates.open')}
            </Button>
            <Button variant="outline" onClick={() => setDialog('stop')}>
              {t('tests.stop.open')}
            </Button>
          </div>
        ) : null}
      </div>
      {manage && dialog === 'dates' ? (
        <ChangeDatesDialog test={test} run={run.data} onOpenChange={close} />
      ) : null}
      {manage && dialog === 'stop' ? <StopDialog testId={test.id} onOpenChange={close} /> : null}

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
          {/* Остановленный тест ждёт анализа: начинают здесь, дальше — S11a. */}
          {test.status !== 'running' && canAnalyse ? <StartPanel test={test} /> : null}
          <Dates run={run.data} running={test.status === 'running'} />
          <ChangeRequests testId={test.id} run={run.data} />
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

export function Dates({ run, running }: { run: Run; running: boolean }) {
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

function Progress({ from, to, today }: { from: string; to: string; today: string }) {
  const { t } = useTranslation()
  const { current, total } = dayOfTest(from, to, today)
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
