import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

import { useMetric } from '@/api/catalog'
import { ApiError } from '@/api/client'
import {
  type BaselineRun,
  type TestCard,
  useApplyBaseline,
  useBaselineDecision,
  useBaselineRun,
  useBaselineRuns,
  useSaveBaseline,
  useStartBaseline,
} from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { formatBytes } from '@/lib/numbers'

import { shortNumber } from './ChangeTable'

/** Полночь по часам аналитика: даты он выбирает в своём поясе. */
function midnight(day: string): string | null {
  return day ? new Date(`${day}T00:00:00`).toISOString() : null
}

/**
 * S9 «Изменить SQL» (R4): правка, оценка, выполнение воркером и перенос чисел в
 * план. Выполненный запрос сам план не меняет — решает аналитик.
 */
export function BaselineEditor({ test }: { test: TestCard }) {
  const { t } = useTranslation()
  const runs = useBaselineRuns(test.id)
  const planRun = useBaselineRun(test.id, test.plan?.baseline_run_id ?? null)
  const metric = useMetric(test.primary_metric_id)
  const start = useStartBaseline(test.id)
  const [open, setOpen] = useState(false)
  // null — аналитик текст ещё не трогал: показываем исходный.
  const [draft, setDraft] = useState<string | null>(null)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [experiment, setExperiment] = useState('')
  const [exposure, setExposure] = useState('')

  const last = runs.data?.[0]
  // Исходный текст: своя последняя правка, запрос из плана, SQL метрики.
  const sql = draft ?? last?.sql ?? planRun.data?.sql ?? metric.data?.versions?.[0]?.sql ?? ''
  const failure = start.error instanceof ApiError ? start.error : null

  function run(event: React.FormEvent) {
    event.preventDefault()
    start.mutate({ sql, start: midnight(from), end: midnight(to), experiment, exposure })
  }

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-serif text-lg font-semibold">{t('tests.sql.title')}</h2>
          <Button
            variant="outline"
            size="sm"
            aria-expanded={open}
            onClick={() => setOpen((current) => !current)}
          >
            {t(open ? 'tests.sql.collapse' : 'tests.sql.edit')}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">{t('tests.sql.hint')}</p>
        {metric.data ? (
          <p className="text-xs text-muted-foreground">
            {t('tests.sql.metric')}{' '}
            <Link to="/settings/metrics" className="underline">
              {metric.data.name}
            </Link>
          </p>
        ) : null}

        {open ? (
          <form className="space-y-3" onSubmit={run}>
            {failure ? <Alert>{failure.message}</Alert> : null}
            <div className="space-y-1.5">
              <Label htmlFor="baseline-sql">{t('tests.sql.text')}</Label>
              <Textarea
                id="baseline-sql"
                rows={8}
                className="font-mono text-xs"
                spellCheck={false}
                value={sql}
                onChange={(event) => setDraft(event.target.value)}
              />
              <p className="text-xs text-muted-foreground">{t('tests.sql.contract')}</p>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field id="baseline-from" type="date" value={from} onChange={setFrom} />
              <Field id="baseline-to" type="date" value={to} onChange={setTo} />
              {sql.includes('{experiment}') ? (
                <Field id="baseline-experiment" value={experiment} onChange={setExperiment} />
              ) : null}
              {sql.includes('{exposure}') ? (
                <Field id="baseline-exposure" value={exposure} onChange={setExposure} />
              ) : null}
            </div>
            <Button type="submit" disabled={start.isPending || sql.trim() === ''}>
              {t('tests.sql.run')}
            </Button>
          </form>
        ) : null}

        {last ? <Run key={last.id} test={test} run={last} /> : null}
      </CardContent>
    </Card>
  )
}

function Field({
  id,
  type,
  value,
  onChange,
}: {
  id: string
  type?: string
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{t(`tests.sql.fields.${id}`)}</Label>
      <Input id={id} type={type} value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  )
}

/** Последний запрос аналитика: цена, ход, агрегаты и что с ними сделать. */
function Run({ test, run }: { test: TestCard; run: BaselineRun }) {
  const { t, i18n } = useTranslation()
  const canConfirm = usePermission('query.confirm')
  const confirm = useBaselineDecision(test.id, 'confirm')
  const refuse = useBaselineDecision(test.id, 'refuse')
  const apply = useApplyBaseline(test.id)
  const [saving, setSaving] = useState(false)
  const failure = [confirm.error, refuse.error, apply.error].find(
    (error) => error instanceof ApiError,
  )
  // Тип метрики виден в каталоге, а здесь это служебное слово.
  const aggregates = Object.entries(run.result_aggregates).filter(
    ([name]) => name !== 'metric_type',
  )
  const versionId = test.plan?.id
  const applied = test.plan?.baseline_run_id === run.id
  const deciding = confirm.isPending || refuse.isPending

  return (
    <section className="space-y-2 border-t pt-3 text-sm" aria-label={t('tests.sql.lastRun')}>
      <h3 className="font-medium">{t('tests.sql.lastRun')}</h3>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <p className="text-xs text-muted-foreground">
        {t('tests.baseline.scanned', { rows: run.estimate_rows ?? '—' })}
        {run.estimate_bytes
          ? ` · ${t('metrics.estimateBytes', { size: formatBytes(run.estimate_bytes, i18n.language) })}`
          : ''}
      </p>

      {run.status === 'needs_confirmation' ? <Alert>{t('metrics.overLimit')}</Alert> : null}
      {run.status === 'needs_confirmation' && canConfirm ? (
        <div className="flex gap-2">
          <Button disabled={deciding} onClick={() => confirm.mutate(run.id)}>
            {t('metrics.confirm')}
          </Button>
          <Button variant="outline" disabled={deciding} onClick={() => refuse.mutate(run.id)}>
            {t('metrics.refuse')}
          </Button>
        </div>
      ) : null}
      {run.status === 'estimated' || run.status === 'confirmed' || run.status === 'running' ? (
        <output>{t('tests.sql.running')}</output>
      ) : null}
      {run.status === 'failed' || run.status === 'refused' ? (
        <Alert>{t('metrics.checkFailed', { code: run.error_message || run.error_code })}</Alert>
      ) : null}

      {run.status === 'done' ? (
        <>
          <ul className="text-xs text-muted-foreground">
            {aggregates.map(([name, value]) => (
              <li key={name}>
                {t(`metrics.aggregates.${name}`, { defaultValue: name })}:{' '}
                {typeof value === 'number' ? shortNumber(value) : String(value)}
              </li>
            ))}
          </ul>
          {applied ? <p>{t('tests.sql.applied')}</p> : null}
          {!applied && !run.plan_fields ? <Alert>{t('tests.sql.unusable')}</Alert> : null}
          <div className="flex flex-wrap gap-2">
            {!applied && run.plan_fields && versionId ? (
              <Button
                disabled={apply.isPending}
                onClick={() => apply.mutate({ runId: run.id, versionId })}
              >
                {t('tests.sql.apply')}
              </Button>
            ) : null}
            <Button
              variant="outline"
              aria-expanded={saving}
              onClick={() => setSaving((current) => !current)}
            >
              {t('tests.sql.save')}
            </Button>
          </div>
          {saving ? <SaveExample testId={test.id} runId={run.id} /> : null}
        </>
      ) : null}
    </section>
  )
}

/** «Сохранить в библиотеку как пример» (M4): пример попадает в предложенные. */
function SaveExample({ testId, runId }: { testId: string; runId: string }) {
  const { t } = useTranslation()
  const save = useSaveBaseline(testId)
  const [title, setTitle] = useState('')
  const [whenToUse, setWhenToUse] = useState('')
  const failure = save.error instanceof ApiError ? save.error : null

  if (save.isSuccess) {
    return (
      <p>
        {t('tests.sql.saved')}{' '}
        <Link to="/settings/queries" className="underline">
          {t('queries.title')}
        </Link>
      </p>
    )
  }

  function send(event: React.FormEvent) {
    event.preventDefault()
    save.mutate({ runId, title: title.trim(), when_to_use: whenToUse.trim() })
  }

  return (
    <form className="space-y-3" onSubmit={send}>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <div className="space-y-1.5">
        <Label htmlFor="example-title">{t('queries.name')}</Label>
        <Input
          id="example-title"
          required
          maxLength={200}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="example-when">{t('queries.whenToUse')}</Label>
        <Textarea
          id="example-when"
          rows={2}
          value={whenToUse}
          onChange={(event) => setWhenToUse(event.target.value)}
        />
      </div>
      <Button type="submit" disabled={save.isPending || title.trim() === ''}>
        {t('common.save')}
      </Button>
    </form>
  )
}
