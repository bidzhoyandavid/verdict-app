import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useMe } from '@/api/auth'
import { ApiError } from '@/api/client'
import { useMemberName } from '@/api/org'
import { type Run, type RunChange, useChangeDecision } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { formatDay } from '@/lib/days'

import { ChangeTable } from './ChangeTable'
import { Buttons } from './RunDialogs'

type Decision = 'approve' | 'return'

/**
 * Просьбы изменить план (15.3): открытая — с «было — стало» и решением,
 * закрытые — строкой истории. Кто вправе решать, говорит сервер (`can_decide`).
 */
export function ChangeRequests({ testId, run }: { testId: string; run: Run }) {
  const { t } = useTranslation()
  if (run.changes.length === 0) return null
  const open = run.changes.find((change) => change.status === 'pending')
  const closed = run.changes.filter((change) => change.status !== 'pending')

  return (
    <Card>
      <CardContent className="space-y-4 p-4">
        <h2 className="font-serif text-lg font-semibold">{t('tests.change.title')}</h2>
        {open ? <Pending testId={testId} run={run} change={open} /> : null}
        {closed.length > 0 ? (
          <ul className="space-y-1 text-sm" aria-label={t('tests.change.history')}>
            {closed.map((change) => (
              <Closed key={change.id} change={change} />
            ))}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  )
}

function Pending({ testId, run, change }: { testId: string; run: Run; change: RunChange }) {
  const { t, i18n } = useTranslation()
  const me = useMe()
  const nameOf = useMemberName()
  const withdraw = useChangeDecision(testId, 'withdraw')
  const [deciding, setDeciding] = useState<Decision | null>(null)
  const failure = withdraw.error instanceof ApiError ? withdraw.error : null
  const author =
    change.requested_by === me.data?.id ? t('tests.card.you') : nameOf(change.requested_by)

  return (
    <section className="space-y-3" aria-label={t('tests.change.pending')}>
      {failure ? <Alert>{failure.message}</Alert> : null}
      <p className="text-sm">
        {t('tests.change.asked', {
          name: author,
          from: change.base_number,
          to: change.number,
        })}
      </p>
      <p className="whitespace-pre-wrap text-sm">
        <span className="text-muted-foreground">{t('tests.dates.reason')}: </span>
        {change.reason}
      </p>
      {change.planned_stop && change.planned_stop !== run.planned_stop ? (
        <p className="text-sm">
          {t('tests.change.newStop', { date: formatDay(change.planned_stop, i18n.language) })}
        </p>
      ) : null}
      <ChangeTable changes={change.diff} />
      <div className="flex flex-wrap gap-2">
        {run.can_decide ? (
          <>
            <Button onClick={() => setDeciding('approve')}>{t('tests.change.approve')}</Button>
            <Button variant="outline" onClick={() => setDeciding('return')}>
              {t('tests.change.return')}
            </Button>
          </>
        ) : null}
        {run.can_withdraw ? (
          <Button
            variant="outline"
            disabled={withdraw.isPending}
            onClick={() => withdraw.mutate({ changeId: change.id })}
          >
            {t('tests.change.withdraw')}
          </Button>
        ) : null}
      </div>
      {deciding ? (
        <DecisionDialog
          testId={testId}
          change={change}
          decision={deciding}
          onOpenChange={(value) => setDeciding(value ? deciding : null)}
        />
      ) : null}
    </section>
  )
}

function Closed({ change }: { change: RunChange }) {
  const { t, i18n } = useTranslation()
  const day = change.closed_at
    ? new Date(change.closed_at).toLocaleDateString(i18n.language, { dateStyle: 'long' })
    : ''
  return (
    <li className="text-muted-foreground">
      {t('tests.change.closed', {
        from: change.base_number,
        to: change.number,
        status: t(`tests.change.statuses.${change.status}`),
        date: day,
      })}
    </li>
  )
}

/** Одобрить — комментарий по желанию; отказать — обязательно объяснить. */
function DecisionDialog({
  testId,
  change,
  decision,
  onOpenChange,
}: {
  testId: string
  change: RunChange
  decision: Decision
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const decide = useChangeDecision(testId, decision)
  const [comment, setComment] = useState('')
  const failure = decide.error instanceof ApiError ? decide.error : null
  const required = decision === 'return'

  function send(event: React.FormEvent) {
    event.preventDefault()
    decide.mutate(
      { changeId: change.id, comment: comment.trim() },
      { onSuccess: () => onOpenChange(false) },
    )
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t(`tests.change.${decision}Title`)}</DialogTitle>
        <DialogDescription>
          {t(`tests.change.${decision}Hint`, { number: change.number })}
        </DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="change-comment">
              {t(required ? 'tests.change.why' : 'tests.verdict.optionalComment')}
            </Label>
            <Textarea
              id="change-comment"
              rows={3}
              required={required}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          <Buttons
            label={t(`tests.change.${decision}`)}
            disabled={decide.isPending || (required && comment.trim() === '')}
            onCancel={() => onOpenChange(false)}
          />
        </form>
      </DialogContent>
    </Dialog>
  )
}
