import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import {
  type AssignmentCheck,
  type TestCard,
  useAssignmentCheckDecision,
  useAssignmentChecks,
  useStartAssignmentCheck,
} from '@/api/tests'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

/**
 * «Проверить назначения» (этап 7, S8/S9): запрос собирает сервер по сохранённому
 * плану, воркер выполняет, экран показывает только числа и выводы кода.
 *
 * Проверка идёт по сохранённой версии: несохранённые правки в неё не попали бы,
 * поэтому, пока они есть, кнопка закрыта.
 */
export function AssignmentCheckPanel({
  test,
  canRun,
  dirty,
}: {
  test: TestCard
  canRun: boolean
  dirty: boolean
}) {
  const { t } = useTranslation()
  const checks = useAssignmentChecks(test.id)
  const start = useStartAssignmentCheck(test.id)
  const last = checks.data?.[0]
  const failure = start.error instanceof ApiError ? start.error : null
  const running = last ? RUNNING.has(last.status) : false

  if (!canRun && !last) return null

  return (
    <section className="space-y-2 border-t pt-3 text-sm" aria-label={t('tests.assignments.check')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">{t('tests.assignments.check')}</h3>
        {canRun ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={dirty || running || start.isPending}
            onClick={() => start.mutate()}
          >
            {t(last ? 'tests.assignments.recheck' : 'tests.assignments.check')}
          </Button>
        ) : null}
      </div>
      {canRun && dirty ? (
        <p className="text-xs text-muted-foreground">{t('tests.assignments.saveFirst')}</p>
      ) : null}
      {failure ? <Alert>{failure.message}</Alert> : null}
      {last ? <CheckResult testId={test.id} check={last} /> : null}
    </section>
  )
}

const RUNNING = new Set<AssignmentCheck['status']>(['estimated', 'confirmed', 'running'])

function CheckResult({ testId, check }: { testId: string; check: AssignmentCheck }) {
  const { t, i18n } = useTranslation()
  const canConfirm = usePermission('query.confirm')
  const confirm = useAssignmentCheckDecision(testId, 'confirm')
  const refuse = useAssignmentCheckDecision(testId, 'refuse')
  const deciding = confirm.isPending || refuse.isPending
  const number = new Intl.NumberFormat(i18n.language)
  const when = (value: string | null) =>
    value
      ? new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }).format(
          new Date(value),
        )
      : '—'

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {t('tests.baseline.scanned', { rows: check.estimate_rows ?? '—' })}
      </p>

      {check.status === 'needs_confirmation' ? <Alert>{t('metrics.overLimit')}</Alert> : null}
      {check.status === 'needs_confirmation' && canConfirm ? (
        <div className="flex gap-2">
          <Button disabled={deciding} onClick={() => confirm.mutate(check.id)}>
            {t('metrics.confirm')}
          </Button>
          <Button variant="outline" disabled={deciding} onClick={() => refuse.mutate(check.id)}>
            {t('metrics.refuse')}
          </Button>
        </div>
      ) : null}
      {RUNNING.has(check.status) ? <output>{t('tests.assignments.running')}</output> : null}
      {check.status === 'failed' || check.status === 'refused' ? (
        <Alert>{t('metrics.checkFailed', { code: check.error_message || check.error_code })}</Alert>
      ) : null}

      {check.status === 'done' ? (
        <>
          {check.findings.length > 0 ? (
            <Alert>
              <ul className="list-disc pl-4">
                {check.findings.map((code) => (
                  <li key={code}>{t(`tests.assignments.findings.${code}`, code)}</li>
                ))}
              </ul>
            </Alert>
          ) : (
            <p>{t('tests.assignments.ok')}</p>
          )}
          <table className="w-full text-xs" aria-label={t('tests.assignments.byVariant')}>
            <thead className="text-muted-foreground">
              <tr>
                <th className="text-left font-normal">{t('tests.assignments.variant')}</th>
                <th className="text-right font-normal">{t('tests.assignments.units')}</th>
                <th className="text-right font-normal">{t('tests.assignments.crossed')}</th>
              </tr>
            </thead>
            <tbody>
              {check.variants.map((row) => (
                <tr key={row.variant}>
                  <td className="font-mono">{row.variant}</td>
                  <td className="text-right">{number.format(row.units)}</td>
                  <td className="text-right">{number.format(row.crossed)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="text-xs text-muted-foreground">
            <li>
              {t('tests.assignments.total', {
                units: check.units === null ? '—' : number.format(check.units),
              })}
            </li>
            <li>
              {t('tests.assignments.period', {
                first: when(check.first_at),
                last: when(check.last_at),
              })}
            </li>
            {Object.entries(check.segments).map(([column, count]) => (
              <li key={column}>{t('tests.assignments.segmentValues', { column, count })}</li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  )
}
