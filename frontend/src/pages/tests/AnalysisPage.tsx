import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  ACTIVE,
  type AnalysisMetric,
  type AnalysisRun,
  type Deviation,
  type Question,
  type Step,
  useAnalysisRuns,
  useAnswer,
  useConfirmAnalysisQuery,
  useRunAction,
  useSetDeviations,
  useStartAnalysis,
} from '@/api/analysis'
import { useMetrics } from '@/api/catalog'
import { ApiError } from '@/api/client'
import { useReport } from '@/api/reports'
import type { TestCard } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { FileSource } from './AnalysisFile'
import { ApprovedPlan } from './ApprovedPlan'
import { ChatPanel } from './ChatPanel'

/** Откуда анализ начинают: срок вышел, остановлен досрочно, идёт или вывод вернули. */
const STARTABLE = new Set(['analysis_due', 'stopped_early', 'analysis', 'conclusion_returned'])
const STEPS = ['data', 'checks', 'effects', 'segments', 'verdict'] as const

/**
 * S11a и S11. Анализ строго по одобренному плану: начать, увидеть запросы и
 * отклонения, запустить, ответить на вопрос, если данные разошлись с планом.
 *
 * Отклонения задаёт ассистент по инструкциям в чате (или человек убирает их
 * здесь); выполнятся они только после подтверждения подписавшего план (15.5).
 */
export function AnalysisPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const runs = useAnalysisRuns(test.id)

  if (!runs.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }
  const current = runs.data[0]
  const live = current && ACTIVE.has(current.status)
  const canStart = STARTABLE.has(test.status) && !live
  // Чат — пока прогон можно изменить или пока он ждёт ответа: агент объясняет
  // вопросы по данным, а решает человек.
  const talking = current?.status === 'draft' || current?.status === 'waiting_answer'

  return (
    <div className="space-y-6 p-6">
      <div>
        <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
        <p className="text-sm text-muted-foreground">{t(`tests.statuses.${test.status}`)}</p>
      </div>
      {test.status === 'stopped_early' ? <Alert>{t('tests.analysis.stoppedEarly')}</Alert> : null}
      {test.status === 'conclusion_returned' ? <ReturnedQuestion testId={test.id} /> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-6">
          {canStart ? <StartPanel test={test} last={current} /> : null}
          {current && (live || !canStart) ? <RunPanel test={test} run={current} /> : null}
        </div>
        {talking ? <ChatPanel testId={test.id} canWrite empty="emptyAnalysis" /> : null}
      </div>

      <ApprovedPlan test={test} />
    </div>
  )
}

/** Вопрос, с которым аналитик вернул вывод: на него отвечает повторный анализ. */
function ReturnedQuestion({ testId }: { testId: string }) {
  const { t } = useTranslation()
  const report = useReport(testId)
  const last = report.data?.review.history[0]
  if (!last || last.decision !== 'returned') return null
  return (
    <Alert tone="info">
      <p className="font-medium">
        {t('tests.conclusion.returnedBy', { name: last.reviewer?.name ?? '—' })}
      </p>
      <p className="whitespace-pre-line">{last.comment}</p>
      <p className="text-xs">{t('tests.conclusion.returnedNext')}</p>
    </Alert>
  )
}

/** Начать анализ: на S10 остановленного теста и на S11a после отмены или возврата. */
export function StartPanel({ test, last }: { test: TestCard; last?: AnalysisRun }) {
  const { t } = useTranslation()
  const [source, setSource] = useState<'warehouse' | 'file'>('warehouse')
  const start = useStartAnalysis(test.id)
  const failure = start.error instanceof ApiError ? start.error : null

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.analysis.start')}</h2>
        {last ? (
          <p className="text-sm text-muted-foreground">
            {t('tests.analysis.lastRun', { status: t(`tests.analysis.statuses.${last.status}`) })}
          </p>
        ) : null}
        <p className="text-sm text-muted-foreground">{t('tests.analysis.byPlan')}</p>
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">{t('tests.analysis.source')}</legend>
          {(['warehouse', 'file'] as const).map((value) => (
            <label key={value} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="analysis-source"
                checked={source === value}
                onChange={() => setSource(value)}
              />
              {t(`tests.analysis.sources.${value}`)}
            </label>
          ))}
        </fieldset>
        {failure ? <Alert>{failure.message}</Alert> : null}
        {source === 'warehouse' ? (
          <Button disabled={start.isPending} onClick={() => start.mutate({ source: 'warehouse' })}>
            {t('tests.analysis.startButton')}
          </Button>
        ) : (
          <FileSource
            test={test}
            pending={start.isPending}
            onStart={(datasetId) => start.mutate({ source: 'file', dataset_id: datasetId })}
          />
        )}
      </CardContent>
    </Card>
  )
}

function RunPanel({ test, run }: { test: TestCard; run: AnalysisRun }) {
  const { t } = useTranslation()
  const launch = useRunAction(test.id, 'launch')
  const confirm = useRunAction(test.id, 'confirm')
  const cancel = useRunAction(test.id, 'cancel')
  const failure = [launch.error, confirm.error, cancel.error].find(
    (error) => error instanceof ApiError,
  )
  const deviations = run.deviations as unknown as Deviation[]
  const busy = launch.isPending || confirm.isPending || cancel.isPending
  const editable = run.status === 'draft'

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.analysis.run')}</h2>
          <span className="text-xs text-muted-foreground">
            {t(`tests.analysis.statuses.${run.status}`)} ·{' '}
            {t(`tests.analysis.sources.${run.source}`)}
          </span>
        </div>
        {failure ? <Alert>{failure.message}</Alert> : null}

        {run.status === 'draft' || run.status === 'awaiting_confirmation' ? (
          <>
            <Deviations testId={test.id} run={run} deviations={deviations} editable={editable} />
            <Queries testId={test.id} run={run} />
          </>
        ) : null}

        {run.status === 'awaiting_confirmation' ? (
          <Alert tone="info">
            {t(run.can_confirm ? 'tests.analysis.youConfirm' : 'tests.analysis.waitsSigner')}
          </Alert>
        ) : null}

        <div className="flex flex-wrap gap-2">
          {run.status === 'draft' ? (
            <Button disabled={busy} onClick={() => launch.mutate(run.id)}>
              {t(deviations.length ? 'tests.analysis.sendToConfirm' : 'tests.analysis.launch')}
            </Button>
          ) : null}
          {run.status === 'awaiting_confirmation' && run.can_confirm ? (
            <Button disabled={busy} onClick={() => confirm.mutate(run.id)}>
              {t('tests.analysis.confirm')}
            </Button>
          ) : null}
          {run.status === 'draft' || run.status === 'awaiting_confirmation' ? (
            <Button variant="outline" disabled={busy} onClick={() => cancel.mutate(run.id)}>
              {t('tests.analysis.cancel')}
            </Button>
          ) : null}
        </div>

        {run.status !== 'draft' && run.status !== 'awaiting_confirmation' ? (
          <Progress testId={test.id} run={run} />
        ) : null}
      </CardContent>
    </Card>
  )
}

/** Отклонения от плана: что попросили, чем это стоит мощности, убрать. */
function Deviations({
  testId,
  run,
  deviations,
  editable,
}: {
  testId: string
  run: AnalysisRun
  deviations: Deviation[]
  editable: boolean
}) {
  const { t } = useTranslation()
  const save = useSetDeviations(testId)
  const failure = save.error instanceof ApiError ? save.error : null
  const name = useMetricName()

  return (
    <section className="space-y-2" aria-label={t('tests.analysis.deviations')}>
      <h3 className="text-sm font-medium">{t('tests.analysis.deviations')}</h3>
      {failure ? <Alert>{failure.message}</Alert> : null}
      {deviations.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {t(editable ? 'tests.analysis.noDeviationsHint' : 'tests.analysis.noDeviations')}
        </p>
      ) : (
        <ul className="space-y-2">
          {deviations.map((item, index) => (
            <li
              key={index}
              className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-sm dark:bg-amber-950/30"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="font-medium">{describe(t, item, name)}</p>
                {editable ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={save.isPending}
                    onClick={() =>
                      save.mutate({
                        runId: run.id,
                        deviations: deviations.filter((_, other) => other !== index),
                      })
                    }
                  >
                    {t('tests.analysis.remove')}
                  </Button>
                ) : null}
              </div>
              {item.instruction ? (
                <p className="text-xs text-muted-foreground">«{item.instruction}»</p>
              ) : null}
              <p className="text-xs">{impactText(t, item.impact)}</p>
              {item.type === 'sql_edit' ? (
                <SqlChange before={item.sql_before} after={item.sql} />
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** Правка SQL рядом с SQL по плану: строки, которых не было, подсвечены. */
function SqlChange({ before = '', after = '' }: { before?: string; after?: string }) {
  const { t } = useTranslation()
  const old = new Set(before.split('\n').map((line) => line.trim()))
  return (
    <pre
      className="overflow-x-auto rounded-md border bg-muted p-2 text-xs"
      aria-label={t('tests.analysis.sqlChange')}
    >
      <code>
        {after.split('\n').map((line, index) => (
          <span
            key={index}
            className={
              old.has(line.trim()) ? 'block' : 'block bg-amber-200/60 dark:bg-amber-800/40'
            }
          >
            {line || ' '}
          </span>
        ))}
      </code>
    </pre>
  )
}

/** Запросы прогона по метрикам: SQL, объём и что с ними сейчас. */
function Queries({ testId, run }: { testId: string; run: AnalysisRun }) {
  const { t } = useTranslation()
  const name = useMetricName()
  const canConfirm = usePermission('query.confirm')
  const confirmQuery = useConfirmAnalysisQuery(testId)

  return (
    <section className="space-y-2" aria-label={t('tests.analysis.queries')}>
      <h3 className="text-sm font-medium">{t('tests.analysis.queries')}</h3>
      {run.metrics.map((metric: AnalysisMetric) => (
        <details key={metric.metric_id} className="rounded-md border p-2 text-sm">
          <summary className="cursor-pointer">
            {name(metric.metric_id)} · {t(`tests.analysis.roles.${metric.role}`)}
            {metric.sql_edited ? ` · ${t('tests.analysis.sqlEdited')}` : ''}
          </summary>
          {metric.skipped ? (
            <p className="text-xs text-muted-foreground">
              {t(`tests.analysis.skipped.${metric.skipped}`, metric.skipped)}
            </p>
          ) : null}
          {metric.query ? (
            <div className="mt-2 space-y-1">
              <pre className="overflow-x-auto rounded-md bg-muted p-2 text-xs">
                <code>{metric.query.sql}</code>
              </pre>
              <p className="text-xs text-muted-foreground">
                {t('tests.baseline.scanned', { rows: metric.query.estimate_rows ?? '—' })}
              </p>
              {metric.query.status === 'needs_confirmation' ? (
                <Alert>{t('metrics.overLimit')}</Alert>
              ) : null}
              {metric.query.status === 'needs_confirmation' && canConfirm ? (
                <Button
                  size="sm"
                  disabled={confirmQuery.isPending}
                  onClick={() => confirmQuery.mutate({ runId: run.id, queryId: metric.query!.id })}
                >
                  {t('metrics.confirm')}
                </Button>
              ) : null}
              {metric.query.status === 'refused' || metric.query.status === 'failed' ? (
                <Alert>{metric.query.error_message || metric.query.error_code}</Alert>
              ) : null}
            </div>
          ) : null}
        </details>
      ))}
    </section>
  )
}

/** S11: шаги конвейера и вопрос при расхождении с планом. Итог — в отчёте (S12). */
function Progress({ testId, run }: { testId: string; run: AnalysisRun }) {
  const { t } = useTranslation()
  const steps = run.steps as unknown as Step[]
  const questions = run.questions as unknown as Question[]
  const byName = new Map(steps.map((step) => [step.name, step]))

  return (
    <div className="space-y-4">
      <ol className="space-y-1 text-sm" aria-label={t('tests.analysis.progress')}>
        {STEPS.map((name) => {
          const step = byName.get(name)
          const state = step?.status ?? 'pending'
          return (
            <li key={name} className="flex justify-between gap-2">
              <span>{t(`tests.analysis.steps.${name}`)}</span>
              <span className={state === 'failed' ? 'text-destructive' : 'text-muted-foreground'}>
                {t(`tests.analysis.stepStatus.${state}`)}
              </span>
            </li>
          )
        })}
      </ol>
      {run.status === 'failed' ? <Alert>{run.error_message || run.error_code}</Alert> : null}
      {run.status === 'waiting_answer' ? (
        <Questions testId={testId} run={run} questions={questions} />
      ) : null}
      {questions.some((question) => question.answer) ? (
        <ul className="text-xs text-muted-foreground">
          {questions
            .filter((question) => question.answer)
            .map((question) => (
              <li key={question.id}>
                {t(`tests.analysis.questions.${question.code}`, question.code)}:{' '}
                {t(`tests.analysis.answers.${question.answer}`)}
              </li>
            ))}
        </ul>
      ) : null}
    </div>
  )
}

function Questions({
  testId,
  run,
  questions,
}: {
  testId: string
  run: AnalysisRun
  questions: Question[]
}) {
  const { t } = useTranslation()
  const answer = useAnswer(testId)
  const name = useMetricName()
  const [chosen, setChosen] = useState<Record<string, string>>({})
  const open = questions.filter((question) => !question.answer)
  const failure = answer.error instanceof ApiError ? answer.error : null

  return (
    <section className="space-y-3" aria-label={t('tests.analysis.question')}>
      <Alert>{t('tests.analysis.mismatch')}</Alert>
      {failure ? <Alert>{failure.message}</Alert> : null}
      {open.map((question) => (
        <fieldset key={question.id} className="space-y-2 text-sm">
          <legend className="font-medium">
            {t(`tests.analysis.questions.${question.code}`, question.code)}
          </legend>
          {question.facts ? (
            <ul className="text-xs text-muted-foreground">
              {Object.entries(question.facts).map(([key, value]) => (
                <li key={key}>
                  {t(`tests.analysis.facts.${key}`, key)}: {fact(key, value, name)}
                </li>
              ))}
            </ul>
          ) : null}
          {question.options.map((option) => (
            <label key={option} className="flex items-center gap-2">
              <input
                type="radio"
                name={`question-${question.id}`}
                checked={chosen[question.id] === option}
                onChange={() => setChosen((current) => ({ ...current, [question.id]: option }))}
              />
              {t(`tests.analysis.answers.${option}`)}
            </label>
          ))}
        </fieldset>
      ))}
      <Button
        disabled={answer.isPending || open.some((question) => !chosen[question.id])}
        onClick={() => answer.mutate({ runId: run.id, answers: chosen })}
      >
        {t('tests.analysis.answer')}
      </Button>
    </section>
  )
}

// --- тексты -------------------------------------------------------------------------------

export type T = ReturnType<typeof useTranslation>['t']

function useMetricName() {
  const metrics = useMetrics(true)
  return (id: string | null | undefined) =>
    metrics.data?.metrics?.find((metric) => metric.id === id)?.name ?? '—'
}

export function describe(t: T, item: Deviation, name: (id?: string | null) => string): string {
  switch (item.type) {
    case 'window':
      return t('tests.analysis.kinds.window', {
        first: item.drop_first_days ?? 0,
        last: item.drop_last_days ?? 0,
      })
    case 'exclude_segment_values':
      return t('tests.analysis.kinds.exclude_segment_values', {
        segment: item.segment,
        values: (item.values ?? []).join(', '),
      })
    case 'outliers':
      return t('tests.analysis.kinds.outliers', {
        q: Math.round((item.upper_q ?? 0.99) * 10000) / 100,
        metric: item.metric_id ? name(item.metric_id) : t('tests.analysis.allMetrics'),
      })
    case 'add_segment':
      return t('tests.analysis.kinds.add_segment', { column: item.column })
    default:
      return t('tests.analysis.kinds.sql_edit', { metric: name(item.metric_id) })
  }
}

export function impactText(t: T, impact?: Record<string, unknown>): string {
  if (!impact) return ''
  const kind = String(impact.kind)
  if (kind === 'window' && impact.mde_relative_after != null) {
    return t('tests.analysis.impact.windowMde', {
      before: format(impact.days_before),
      after: format(impact.days_after),
      mdeBefore: percent(impact.mde_relative_before),
      mdeAfter: percent(impact.mde_relative_after),
    })
  }
  if (kind === 'window') {
    return t('tests.analysis.impact.window', {
      before: format(impact.days_before),
      after: format(impact.days_after),
    })
  }
  return t(`tests.analysis.impact.${kind}`)
}

/** Факт вопроса для человека: доли — процентами, метрика — именем, группы — парами. */
export function fact(key: string, value: unknown, name: (id?: string | null) => string): string {
  if (key === 'metric_id') return name(String(value))
  if (key === 'share' || key === 'reached') return percent(value)
  if (Array.isArray(value)) return value.join(', ')
  if (value && typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([group, count]) => `${group}: ${key === 'expected' ? percent(count) : format(count)}`)
      .join(', ')
  }
  return format(value)
}

export function percent(value: unknown): string {
  return typeof value === 'number' ? `${Math.round(value * 1000) / 10} %` : '—'
}

export function format(value: unknown): string {
  if (typeof value === 'number') return String(Math.round(value * 10000) / 10000)
  if (value === null || value === undefined) return '—'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
