import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Report, useDecide, useDecision } from '@/api/reports'
import { type TestCard, useRun } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

import { ChangeRequests } from './ChangeRequests'

const KINDS = ['ship', 'no_ship', 'extend'] as const
type Kind = (typeof KINDS)[number]

/**
 * S14. Решение команды после одобрения вывода: выкатить, не выкатывать или
 * продлить, с обоснованием. «Продлить» — новая версия плана на одобрение: пока
 * её не подписали, здесь видна просьба, а решать заново нельзя.
 */
export function DecisionPanel({ test, report }: { test: TestCard; report: Report }) {
  const { t } = useTranslation()
  const state = useDecision(test.id)
  const run = useRun(test.id)
  if (!state.data) return null
  const { history } = state.data

  return (
    <Card>
      <CardContent className="space-y-4 pt-6">
        <h2 className="font-serif text-lg font-semibold">{t('tests.decision.title')}</h2>
        {history.length ? (
          <ul className="space-y-2 text-sm" aria-label={t('tests.decision.history')}>
            {history.map((item) => (
              <li key={item.id} className="rounded-md border p-2">
                <p className="font-medium">
                  {t(`tests.decision.made.${item.kind}`, { name: item.decided_by?.name ?? '—' })}
                </p>
                <p className="whitespace-pre-line">{item.reason}</p>
              </li>
            ))}
          </ul>
        ) : null}
        {state.data.extension_pending ? (
          <Alert tone="info">{t('tests.decision.extensionPending')}</Alert>
        ) : null}
        {state.data.can_decide ? (
          <DecisionForm
            test={test}
            report={report}
            days={state.data.duration_days}
            shipClosed={state.data.ship_needs_analyst}
          />
        ) : null}
        {run.data && state.data.extension_pending ? (
          <ChangeRequests testId={test.id} run={run.data} />
        ) : null}
      </CardContent>
    </Card>
  )
}

function DecisionForm({
  test,
  report,
  days,
  shipClosed,
}: {
  test: TestCard
  report: Report
  days: number | null
  shipClosed: boolean
}) {
  const { t } = useTranslation()
  const decide = useDecide(test.id)
  const [kind, setKind] = useState<Kind | null>(null)
  const [reason, setReason] = useState('')
  const [duration, setDuration] = useState(String((days ?? 0) + 7))
  const failure = decide.error instanceof ApiError ? decide.error : null
  const ready =
    kind !== null && reason.trim() !== '' && (kind !== 'extend' || Number(duration) > (days ?? 0))

  function send(event: React.FormEvent) {
    event.preventDefault()
    if (!kind) return
    decide.mutate({
      run_id: report.run_id,
      kind,
      reason: reason.trim(),
      duration_days: kind === 'extend' ? Number(duration) : null,
    })
  }

  return (
    <form className="space-y-4" onSubmit={send}>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">{t('tests.decision.choose')}</legend>
        {KINDS.map((option) => (
          <label key={option} className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="decision"
              value={option}
              checked={kind === option}
              disabled={option === 'ship' && shipClosed}
              onChange={() => setKind(option)}
            />
            {t(`tests.decision.kinds.${option}`)}
          </label>
        ))}
        {shipClosed ? (
          <p className="text-xs text-muted-foreground">{t('tests.decision.shipClosed')}</p>
        ) : null}
      </fieldset>
      {kind === 'extend' ? (
        <div className="space-y-1.5">
          <Label htmlFor="decision-days">{t('tests.decision.days', { days: days ?? '—' })}</Label>
          <Input
            id="decision-days"
            type="number"
            min={(days ?? 0) + 1}
            max={365}
            value={duration}
            onChange={(event) => setDuration(event.target.value)}
          />
          <p className="text-xs text-muted-foreground">{t('tests.decision.extendHint')}</p>
        </div>
      ) : null}
      <div className="space-y-1.5">
        <Label htmlFor="decision-reason">{t('tests.decision.reason')}</Label>
        <Textarea
          id="decision-reason"
          rows={3}
          required
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </div>
      <Button type="submit" disabled={decide.isPending || !ready}>
        {t('tests.decision.submit')}
      </Button>
    </form>
  )
}
