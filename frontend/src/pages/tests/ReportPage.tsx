import { Tabs } from 'radix-ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { Deviation } from '@/api/analysis'
import { ApiError } from '@/api/client'
import {
  type Check,
  type Comparison,
  type Figure,
  type Report,
  type ReportMetric,
  type SegmentReport,
  useReport,
  type VerdictResult,
} from '@/api/reports'
import type { TestCard } from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { PlotlyChart } from '@/components/PlotlyChart'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { describe, fact, format, impactText, type T } from './AnalysisPage'
import { ApprovedPlan } from './ApprovedPlan'
import { ChatPanel } from './ChatPanel'
import { ConclusionPanel } from './ConclusionPanel'
import { DecisionPanel } from './DecisionPanel'
import { TestRecord } from './TestRecord'

type Mode = 'team' | 'detailed'

/**
 * S12 и S12b. Отчёт по готовому анализу: вердикт простыми словами для
 * команды и подробный отчёт для аналитика. Числа — из прогона, экран их не
 * пересчитывает. Аналитику по умолчанию открывается «Подробно», остальным —
 * «Для команды»; переключиться может каждый. После решения тот же экран —
 * карточка завершённого теста (S17): только чтение, плюс ход теста и задача.
 */
export function ReportPage({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const canReview = usePermission('tests.review')
  const [mode, setMode] = useState<Mode>(canReview ? 'detailed' : 'team')
  const canManage = usePermission('tests.manage')
  const report = useReport(test.id)
  // Спросить про отчёт и заказать проверку — пока вывод на проверке: потом
  // по нему уже решают, а не считают.
  const talking = test.status === 'conclusion_review'
  // S17: после решения это карточка завершённого теста — итог сверху, ход теста снизу.
  const closed = test.status === 'decided'

  const missing = report.error instanceof ApiError && report.error.status === 404
  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="font-serif text-2xl font-semibold">{test.name}</h1>
          <p className="text-sm text-muted-foreground">{t(`tests.statuses.${test.status}`)}</p>
        </div>
        <fieldset className="flex gap-2">
          <legend className="sr-only">{t('tests.report.mode')}</legend>
          {(['team', 'detailed'] as const).map((option) => (
            <Button
              key={option}
              variant={mode === option ? 'default' : 'outline'}
              aria-pressed={mode === option}
              onClick={() => setMode(option)}
            >
              {t(`tests.report.modes.${option}`)}
            </Button>
          ))}
        </fieldset>
      </div>
      {/* Досрочная остановка — оговорка вердикта: её пишет карточка вердикта. */}
      {missing ? <Alert tone="info">{t('tests.report.notReady')}</Alert> : null}
      {report.error && !missing ? <Alert>{(report.error as Error).message}</Alert> : null}
      {!report.data && !report.error ? (
        <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
      ) : null}

      {report.data ? (
        <>
          {closed ? <DecisionPanel test={test} report={report.data} /> : null}
          <VerdictCard report={report.data} />
          <ConclusionPanel testId={test.id} report={report.data} />
          {test.status === 'concluded' ? <DecisionPanel test={test} report={report.data} /> : null}
          {mode === 'team' ? (
            <TeamView report={report.data} />
          ) : (
            <DetailedView report={report.data} />
          )}
          <div className="grid gap-6 lg:grid-cols-2">
            <ExtraChecks report={report.data} />
            {talking ? (
              <ChatPanel testId={test.id} canWrite={canManage} empty="emptyReport" />
            ) : null}
          </div>
        </>
      ) : null}
      {closed ? <TestRecord test={test} /> : null}
      <ApprovedPlan test={test} />
    </div>
  )
}

// --- вердикт ------------------------------------------------------------------------------

function VerdictCard({ report }: { report: Report }) {
  const { t } = useTranslation()
  const verdict = report.verdict as unknown as VerdictResult
  const primary = primaryOf(report)
  const row = primary ? rowFor(primary, verdict.variant) : undefined
  const name = metricName(t, primary)
  const guards = Object.values(verdict.guardrails_worse ?? {})
    .flat()
    .map((id) =>
      metricName(
        t,
        report.metrics.find((metric) => metric.metric_id === id),
      ),
    )

  return (
    <Card>
      <CardContent className="space-y-2 p-4" aria-label={t('tests.report.verdict')}>
        <p className="text-xs uppercase text-muted-foreground">{t('tests.report.verdict')}</p>
        <p className="font-serif text-xl font-semibold">
          {t(`tests.analysis.verdicts.${verdict.code}`)}
        </p>
        <p className="text-sm">
          {t(`tests.report.plain.${verdict.code}`, {
            variant: verdict.variant ?? '',
            metric: name,
            change: row && primary ? change(t, primary.metric_type, row) : '',
            guards: guards.join(', '),
          })}
        </p>
        {verdict.caveats?.length ? (
          <p className="text-xs text-muted-foreground">
            {t('tests.analysis.caveats', {
              list: verdict.caveats
                .map((code) => t(`tests.analysis.questions.${code}`, code))
                .join('; '),
            })}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}

/** «Для команды»: главные цифры словами и что изменилось против плана. */
function TeamView({ report }: { report: Report }) {
  const { t } = useTranslation()
  const changed = report.instructions.length + report.data_deviations.length
  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.report.mainNumbers')}</h2>
        <ul className="space-y-2 text-sm">
          {report.metrics.flatMap((metric) =>
            (metric.comparisons as unknown as Comparison[]).map((row) => (
              <li key={`${metric.metric_id}-${row.variant}`}>
                <span className="font-medium">{metricName(t, metric)}</span>{' '}
                <span className="text-muted-foreground">
                  ({t(`tests.analysis.roles.${metric.role}`)}, {row.variant})
                </span>
                : {value(metric.metric_type, row.control_mean)} →{' '}
                {value(metric.metric_type, row.treatment_mean)} ·{' '}
                {t(`tests.report.outcomes.${row.outcome}`)}
              </li>
            )),
          )}
        </ul>
        <p className="text-xs text-muted-foreground">
          {changed
            ? t('tests.report.changedFromPlan', { count: changed })
            : t('tests.analysis.noDeviations')}
        </p>
      </CardContent>
    </Card>
  )
}

// --- подробно -----------------------------------------------------------------------------

function DetailedView({ report }: { report: Report }) {
  const { t } = useTranslation()
  const primary = primaryOf(report)
  const daily = primary ? figureOf(report, `daily:${primary.metric_id}`) : undefined

  return (
    <div className="space-y-6">
      <Deviations report={report} />
      <MetricsTable report={report} />
      <section className="space-y-3" aria-label={t('tests.report.effects')}>
        <h2 className="font-serif text-lg font-semibold">{t('tests.report.effects')}</h2>
        <div className="grid gap-4 lg:grid-cols-2">
          {report.metrics.map((metric) => {
            const figure = figureOf(report, `effect:${metric.metric_id}`)
            return figure ? (
              <PlotlyChart
                key={metric.metric_id}
                figure={figure}
                title={t('tests.report.effectOf', { metric: metricName(t, metric) })}
              />
            ) : null
          })}
          {daily && primary ? (
            <PlotlyChart
              figure={daily}
              title={t('tests.report.dailyOf', { metric: metricName(t, primary) })}
            />
          ) : primary ? (
            <NoDynamics metric={primary} />
          ) : null}
        </div>
      </section>
      <Methods report={report} />
      <ReportTabs report={report} />
    </div>
  )
}

function Deviations({ report }: { report: Report }) {
  const { t } = useTranslation()
  const name = nameById(t, report)
  const instructions = report.instructions as unknown as Deviation[]
  return (
    <section className="space-y-2" aria-label={t('tests.analysis.deviations')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.analysis.deviations')}</h2>
      {!instructions.length && !report.data_deviations.length ? (
        <p className="text-sm text-muted-foreground">{t('tests.analysis.noDeviations')}</p>
      ) : null}
      <ul className="space-y-2 text-sm">
        {instructions.map((item, index) => (
          <li key={`i-${index}`} className="rounded-md border p-2">
            <p>{describe(t, item, name)}</p>
            {item.impact ? (
              <p className="text-xs text-muted-foreground">{impactText(t, item.impact)}</p>
            ) : null}
            {report.instructions_confirmed_by ? (
              <p className="text-xs text-muted-foreground">
                {t('tests.report.confirmedBy', { name: report.instructions_confirmed_by.name })}
              </p>
            ) : null}
          </li>
        ))}
        {report.data_deviations.map((item, index) => (
          <li key={`d-${index}`} className="rounded-md border p-2">
            <p>{t(`tests.analysis.questions.${item.code}`, item.code)}</p>
            <p className="text-xs text-muted-foreground">
              {Object.entries(item.facts)
                .map(
                  ([key, raw]) =>
                    `${t(`tests.analysis.facts.${key}`, key)}: ${fact(key, raw, name)}`,
                )
                .join(' · ')}
            </p>
            {item.answer ? (
              <p className="text-xs">
                {t('tests.report.answered', {
                  answer: t(`tests.analysis.answers.${item.answer}`),
                  name: item.answered_by?.name ?? '—',
                })}
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">{t('tests.report.noQuestion')}</p>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

function MetricsTable({ report }: { report: Report }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-2" aria-label={t('tests.report.metrics')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.report.metrics')}</h2>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted-foreground">
            <tr>
              {(
                ['metric', 'variant', 'control', 'treatment', 'effect', 'interval', 'p'] as const
              ).map((column) => (
                <th key={column} className="px-2 py-1 font-medium">
                  {t(`tests.report.columns.${column}`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {report.metrics.flatMap((metric) =>
              (metric.comparisons as unknown as Comparison[]).map((row) => (
                <tr key={`${metric.metric_id}-${row.variant}`} className="border-t">
                  <td className="px-2 py-1">
                    {metricName(t, metric)}{' '}
                    <span className="text-xs text-muted-foreground">
                      {t(`tests.analysis.roles.${metric.role}`)}
                    </span>
                  </td>
                  <td className="px-2 py-1">{row.variant}</td>
                  <td className="px-2 py-1">{value(metric.metric_type, row.control_mean)}</td>
                  <td className="px-2 py-1">{value(metric.metric_type, row.treatment_mean)}</td>
                  <td className="px-2 py-1">{change(t, metric.metric_type, row)}</td>
                  <td className="px-2 py-1">
                    {t('tests.report.intervalValue', {
                      level: Math.round(row.ci_level * 1000) / 10,
                      low: diff(t, metric.metric_type, row.ci_low),
                      high: diff(t, metric.metric_type, row.ci_high),
                    })}
                  </td>
                  <td className="px-2 py-1">
                    {format(row.p_adjusted ?? row.p_value)}
                    {row.significant ? ' *' : ''}
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">{t('tests.report.significantNote')}</p>
    </section>
  )
}

function Methods({ report }: { report: Report }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-2" aria-label={t('tests.report.method')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.report.method')}</h2>
      <ul className="space-y-1 text-sm">
        {report.metrics.map((metric) => {
          const method = metric.method as {
            method: string
            reason: string
            correction: string
            correction_reason: string | null
          }
          return (
            <li key={metric.metric_id}>
              <span className="font-medium">{metricName(t, metric)}</span>:{' '}
              {t(`tests.report.methods.${method.method}`, method.method)} —{' '}
              {t(`tests.report.reasons.${method.reason}`, method.reason)}
              {method.correction_reason
                ? ` ${t('tests.report.correction', {
                    name: t(`tests.report.corrections.${method.correction}`, method.correction),
                  })}`
                : ''}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function NoDynamics({ metric }: { metric: ReportMetric }) {
  const { t } = useTranslation()
  const reason = String((metric.dynamics as { skipped?: string }).skipped ?? 'no_day')
  return (
    <p className="self-center text-sm text-muted-foreground">
      {t(`tests.report.noDynamics.${reason}`, { metric: metricName(t, metric) })}
    </p>
  )
}

// --- вкладки (S12b) -----------------------------------------------------------------------

const TABS = ['checks', 'segments', 'charts', 'queries'] as const

function ReportTabs({ report }: { report: Report }) {
  const { t } = useTranslation()
  return (
    <Tabs.Root defaultValue="checks" className="space-y-3">
      <Tabs.List className="flex flex-wrap gap-1 border-b" aria-label={t('tests.report.tabsLabel')}>
        {TABS.map((tab) => (
          <Tabs.Trigger
            key={tab}
            value={tab}
            className="-mb-px border-b-2 border-transparent px-3 py-2 text-sm data-[state=active]:border-primary data-[state=active]:font-medium"
          >
            {t(`tests.report.tabs.${tab}`)}
          </Tabs.Trigger>
        ))}
      </Tabs.List>
      <Tabs.Content value="checks">
        <Checks report={report} />
      </Tabs.Content>
      <Tabs.Content value="segments">
        <Segments report={report} />
      </Tabs.Content>
      <Tabs.Content value="charts">
        <Charts report={report} />
      </Tabs.Content>
      <Tabs.Content value="queries">
        <Queries report={report} />
      </Tabs.Content>
    </Tabs.Root>
  )
}

function Checks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const name = nameById(t, report)
  const checks = report.checks as unknown as Check[]
  return (
    <ul className="space-y-3">
      {checks.map((check, index) => (
        <li key={`${check.code}-${index}`} className="space-y-1 rounded-md border p-3 text-sm">
          <div className="flex justify-between gap-2">
            <span className="font-medium">
              {t(`tests.report.checks.${check.code}.title`)}
              {check.metric_id ? ` · ${name(check.metric_id)}` : ''}
            </span>
            <span
              className={check.status === 'warning' ? 'text-destructive' : 'text-muted-foreground'}
            >
              {t(`tests.report.checkStatus.${check.status}`)}
            </span>
          </div>
          <p className="text-xs">{t(`tests.report.checks.${check.code}.why`)}</p>
          <p className="font-mono text-xs text-muted-foreground">
            {t(`tests.report.checks.${check.code}.formula`)}
          </p>
          <p className="text-xs text-muted-foreground">{facts(t, check.facts, name)}</p>
        </li>
      ))}
    </ul>
  )
}

function Segments({ report }: { report: Report }) {
  const { t } = useTranslation()
  const segments = report.segments as unknown as SegmentReport[]
  const primary = primaryOf(report)
  if (!segments.length) {
    return <p className="text-sm text-muted-foreground">{t('tests.report.noSegments')}</p>
  }
  return (
    <div className="space-y-4">
      <Alert tone="info">{t('tests.report.segmentsNote')}</Alert>
      {segments.map((segment, index) => {
        const figure = figureOf(report, `segments:${index}`)
        return (
          <section
            key={`${segment.segment}-${segment.variant}`}
            className="space-y-2"
            aria-label={t('tests.report.segmentOf', { segment: segment.segment })}
          >
            <h3 className="font-medium">
              {t('tests.report.segmentOf', { segment: segment.segment })} · {segment.variant}
            </h3>
            {segment.skipped_reason ? (
              <p className="text-sm text-muted-foreground">
                {t(`tests.report.segmentSkipped.${segment.skipped_reason}`)}
              </p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  {t('tests.report.heterogeneity', { p: format(segment.heterogeneity_p) })}
                  {segment.scale === 'linearized' ? ` ${t('tests.report.linearized')}` : ''}
                </p>
                {figure ? (
                  <PlotlyChart
                    figure={figure}
                    title={t('tests.report.segmentOf', { segment: segment.segment })}
                  />
                ) : null}
                <ul className="text-xs">
                  {segment.effects.map((item) => (
                    <li key={item.value}>
                      {item.value}: {diff(t, primary?.metric_type ?? 'mean', item.absolute_diff)} (
                      {diff(t, primary?.metric_type ?? 'mean', item.ci_low)} …{' '}
                      {diff(t, primary?.metric_type ?? 'mean', item.ci_high)}), n ={' '}
                      {item.n_control + item.n_treatment}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        )
      })}
    </div>
  )
}

function Charts({ report }: { report: Report }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-6">
      {report.metrics.map((metric) => {
        const cumulative = figureOf(report, `cumulative:${metric.metric_id}`)
        const spread = figureOf(report, `distribution:${metric.metric_id}`)
        return (
          <section key={metric.metric_id} className="space-y-2" aria-label={metricName(t, metric)}>
            <h3 className="font-medium">{metricName(t, metric)}</h3>
            <div className="grid gap-4 lg:grid-cols-2">
              {cumulative ? (
                <PlotlyChart
                  figure={cumulative}
                  title={t('tests.report.cumulativeOf', { metric: metricName(t, metric) })}
                />
              ) : (
                <NoDynamics metric={metric} />
              )}
              {spread ? (
                <PlotlyChart
                  figure={spread}
                  title={t('tests.report.distributionOf', { metric: metricName(t, metric) })}
                />
              ) : null}
            </div>
          </section>
        )
      })}
      <p className="text-xs text-muted-foreground">{t('tests.report.peekingNote')}</p>
    </div>
  )
}

function Queries({ report }: { report: Report }) {
  const { t } = useTranslation()
  if (report.dataset) {
    const dataset = report.dataset as { filename?: string; rows?: number }
    return (
      <p className="text-sm">
        {t('tests.report.fromFile', { name: dataset.filename ?? '', rows: dataset.rows ?? 0 })}
      </p>
    )
  }
  return (
    <ul className="space-y-3">
      {report.queries.map((query) => (
        <li key={query.metric_id} className="space-y-2 rounded-md border p-3 text-sm">
          <p className="font-medium">{query.metric_name ?? query.metric_id}</p>
          <pre className="overflow-x-auto rounded bg-muted p-2 font-mono text-xs">{query.sql}</pre>
          <p className="text-xs text-muted-foreground">
            {[
              t('tests.report.query.status', {
                status: t(`tests.report.queryStatus.${query.status}`, query.status),
              }),
              query.elapsed_ms != null
                ? t('tests.report.query.elapsed', { seconds: format(query.elapsed_ms / 1000) })
                : null,
              query.result_rows != null
                ? t('tests.report.query.rows', { rows: query.result_rows })
                : null,
              query.run_by ? t('tests.report.query.runBy', { name: query.run_by.name }) : null,
              query.cost_confirmed_by
                ? t('tests.report.query.costBy', { name: query.cost_confirmed_by.name })
                : null,
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
          {query.columns.length ? (
            <p className="text-xs text-muted-foreground">
              {t('tests.report.query.columns', {
                list: query.columns.map((column) => String(column.name)).join(', '),
              })}
            </p>
          ) : null}
        </li>
      ))}
      {report.instructions_confirmed_by ? (
        <li className="text-xs text-muted-foreground">
          {t('tests.report.confirmedBy', { name: report.instructions_confirmed_by.name })}
        </li>
      ) : null}
    </ul>
  )
}

// --- числа --------------------------------------------------------------------------------

// --- проверки из чата ---------------------------------------------------------------------

/** Проверки по просьбе: тот же расчёт с вариацией. Вывод не меняют — помечено явно. */
function ExtraChecks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const name = nameById(t, report)
  return (
    <section className="space-y-2" aria-label={t('tests.report.extra.title')}>
      <h2 className="font-serif text-lg font-semibold">{t('tests.report.extra.title')}</h2>
      <p className="text-xs text-muted-foreground">{t('tests.report.extra.note')}</p>
      {!report.extra_checks.length ? (
        <p className="text-sm text-muted-foreground">{t('tests.report.extra.none')}</p>
      ) : null}
      <ul className="space-y-3 text-sm">
        {report.extra_checks.map((check) => (
          <li key={check.run_id} className="space-y-1 rounded-md border p-3">
            <p className="font-medium">«{check.request}»</p>
            <p className="text-xs text-muted-foreground">
              {(check.variations as unknown as Deviation[])
                .map((item) => describe(t, item, name))
                .join(' · ')}
              {check.requested_by ? ` · ${check.requested_by.name}` : ''}
            </p>
            {check.status === 'done' ? (
              <ul className="space-y-1">
                {check.metrics.flatMap((raw) => {
                  const metric = raw as unknown as ReportMetric
                  return (metric.comparisons as unknown as Comparison[]).map((row) => (
                    <li key={`${metric.metric_id}-${row.variant}`}>
                      {metricName(t, metric)}, {row.variant}: {change(t, metric.metric_type, row)}{' '}
                      <span className="text-xs text-muted-foreground">
                        {t('tests.report.intervalValue', {
                          level: Math.round(row.ci_level * 1000) / 10,
                          low: diff(t, metric.metric_type, row.ci_low),
                          high: diff(t, metric.metric_type, row.ci_high),
                        })}
                      </span>
                    </li>
                  ))
                })}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">
                {t(`tests.report.extra.statuses.${check.status}`, check.status)}
              </p>
            )}
            {check.questions.length ? (
              <p className="text-xs text-muted-foreground">
                {t('tests.report.extra.caveats', {
                  list: check.questions
                    .map((code) => t(`tests.analysis.questions.${code}`, code))
                    .join('; '),
                })}
              </p>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  )
}

function figureOf(report: Report, key: string): Figure | undefined {
  return report.charts[key] as unknown as Figure | undefined
}

function primaryOf(report: Report): ReportMetric | undefined {
  return report.metrics.find((metric) => metric.role === 'primary')
}

function rowFor(metric: ReportMetric, variant: string | null): Comparison | undefined {
  const rows = metric.comparisons as unknown as Comparison[]
  return rows.find((row) => row.variant === variant) ?? rows[0]
}

function metricName(t: T, metric: ReportMetric | undefined): string {
  return metric?.name ?? t('tests.report.deletedMetric')
}

function nameById(t: T, report: Report) {
  return (id?: string | null) =>
    metricName(
      t,
      report.metrics.find((metric) => metric.metric_id === id),
    )
}

/** Значение метрики: доля — процентами, остальное — числом. */
function value(type: string, raw: number | null | undefined): string {
  if (raw == null) return '—'
  if (type === 'proportion') return `${round(raw * 100)} %`
  return String(round(raw))
}

/** Разница: у доли — в процентных пунктах, иначе — в единицах метрики. */
function diff(t: T, type: string, raw: number | null | undefined): string {
  if (raw == null) return '—'
  const sign = raw > 0 ? '+' : ''
  if (type === 'proportion') return t('tests.report.pp', { value: `${sign}${round(raw * 100)}` })
  return `${sign}${round(raw)}`
}

function change(t: T, type: string, row: Comparison): string {
  const lift = row.relative_lift
  const relative = lift == null ? '' : ` (${lift > 0 ? '+' : ''}${round(lift * 100)} %)`
  return `${diff(t, type, row.absolute_diff)}${relative}`
}

function round(raw: number): number {
  return Math.round(raw * 1000) / 1000
}

function facts(t: T, raw: Record<string, unknown>, name: (id?: string | null) => string): string {
  return Object.entries(raw)
    .filter(([, item]) => item !== null && item !== undefined)
    .map(([key, item]) => `${t(`tests.report.facts.${key}`, key)}: ${fact(key, item, name)}`)
    .join(' · ')
}
