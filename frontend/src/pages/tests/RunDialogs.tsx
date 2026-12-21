import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import {
  type Run,
  STOP_REASONS,
  type StopReason,
  type TestCard,
  useMoveStart,
  usePreviewChange,
  useRequestChange,
  useStopEarly,
} from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { addDays, daysBetween, formatDay } from '@/lib/days'

import { ChangeTable } from './ChangeTable'

/**
 * S10b. «Изменить даты». До запуска сдвигается только день запуска — сразу и
 * без новой версии. Идущему тесту новая дата остановки — это новый срок плана:
 * новая версия, пересчёт мощности и подпись аналитика (15.3).
 */
export function ChangeDatesDialog({
  test,
  run,
  onOpenChange,
}: {
  test: TestCard
  run: Run
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const started = run.started_on

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.dates.title')}</DialogTitle>
        {started ? (
          <NewStop test={test} run={run} startedOn={started} onDone={() => onOpenChange(false)} />
        ) : (
          <NewStart testId={test.id} run={run} onDone={() => onOpenChange(false)} />
        )}
      </DialogContent>
    </Dialog>
  )
}

function NewStart({ testId, run, onDone }: { testId: string; run: Run; onDone: () => void }) {
  const { t } = useTranslation()
  const move = useMoveStart(testId)
  const [day, setDay] = useState(run.planned_start ?? run.today)
  const [reason, setReason] = useState('')
  const failure = move.error instanceof ApiError ? move.error : null

  function send(event: React.FormEvent) {
    event.preventDefault()
    move.mutate({ planned_start: day, reason: reason.trim() }, { onSuccess: onDone })
  }

  return (
    <>
      <DialogDescription>{t('tests.dates.startHint')}</DialogDescription>
      <form className="mt-4 space-y-4" onSubmit={send}>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <div className="space-y-1.5">
          <Label htmlFor="planned-start">{t('tests.dates.plannedStart')}</Label>
          <Input
            id="planned-start"
            type="date"
            required
            min={run.today}
            value={day}
            onChange={(event) => setDay(event.target.value)}
          />
        </div>
        <Reason value={reason} onChange={setReason} />
        <Buttons
          label={t('tests.dates.apply')}
          disabled={move.isPending || !day || reason.trim() === ''}
          onCancel={onDone}
        />
      </form>
    </>
  )
}

function NewStop({
  test,
  run,
  startedOn,
  onDone,
}: {
  test: TestCard
  run: Run
  startedOn: string
  onDone: () => void
}) {
  const { t, i18n } = useTranslation()
  const preview = usePreviewChange(test.id)
  const request = useRequestChange(test.id)
  const [day, setDay] = useState('')
  const [reason, setReason] = useState('')
  // Остановка не раньше завтра: сегодняшний день теста ещё идёт.
  const earliest = addDays(run.today > startedOn ? run.today : startedOn, 1)
  const days = day && day >= earliest ? daysBetween(startedOn, day) : null
  const versionId = test.plan?.id
  const failure = [request.error, preview.error].find((error) => error instanceof ApiError) as
    ApiError | undefined

  function pick(value: string) {
    setDay(value)
    preview.reset()
    const count = value && value >= earliest ? daysBetween(startedOn, value) : null
    if (count !== null && versionId) {
      preview.mutate({ version_id: versionId, fields: { duration_days: count } })
    }
  }

  function send(event: React.FormEvent) {
    event.preventDefault()
    if (days === null || !versionId) return
    request.mutate(
      { version_id: versionId, fields: { duration_days: days }, reason: reason.trim() },
      { onSuccess: onDone },
    )
  }

  const shown = preview.data && days !== null ? preview.data : null

  return (
    <>
      <DialogDescription>{t('tests.dates.stopHint')}</DialogDescription>
      <form className="mt-4 space-y-4" onSubmit={send}>
        {failure ? <Alert>{failure.message}</Alert> : null}
        <p className="text-sm text-muted-foreground">
          {t('tests.dates.current', {
            date: run.planned_stop ? formatDay(run.planned_stop, i18n.language) : '—',
          })}
        </p>
        <div className="space-y-1.5">
          <Label htmlFor="new-stop">{t('tests.dates.plannedStop')}</Label>
          <Input
            id="new-stop"
            type="date"
            required
            min={earliest}
            value={day}
            onChange={(event) => pick(event.target.value)}
          />
          {days !== null ? (
            <p className="text-xs text-muted-foreground">
              {t('tests.dates.days', { count: days })}
            </p>
          ) : null}
        </div>
        {shown ? (
          <div className="space-y-2" aria-label={t('tests.dates.recount')}>
            <h3 className="text-sm font-medium">{t('tests.dates.recount')}</h3>
            <ChangeTable changes={shown.diff} />
            <Alert tone="info">
              {t(shown.needs_approval ? 'tests.dates.needsApproval' : 'tests.dates.selfSigned')}
            </Alert>
          </div>
        ) : null}
        <Reason value={reason} onChange={setReason} />
        <Buttons
          label={t(
            shown && !shown.needs_approval ? 'tests.dates.apply' : 'tests.dates.askApproval',
          )}
          disabled={request.isPending || !shown || reason.trim() === ''}
          onCancel={onDone}
        />
      </form>
    </>
  )
}

/** S10b. «Остановить досрочно»: причина и подробности обязательны. */
export function StopDialog({
  testId,
  onOpenChange,
}: {
  testId: string
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const stop = useStopEarly(testId)
  const [reason, setReason] = useState<StopReason | null>(null)
  const [details, setDetails] = useState('')
  const failure = stop.error instanceof ApiError ? stop.error : null

  function send(event: React.FormEvent) {
    event.preventDefault()
    if (!reason) return
    // После остановки экран сам покажет новый статус: окно закрываем вместе с ним.
    stop.mutate({ reason, details: details.trim() }, { onSuccess: () => onOpenChange(false) })
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.stop.title')}</DialogTitle>
        <DialogDescription>{t('tests.stop.hint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          <fieldset className="space-y-1.5">
            <legend className="text-sm font-medium">{t('tests.run.reason')}</legend>
            {STOP_REASONS.map((name) => (
              <label key={name} className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="stop-reason"
                  checked={reason === name}
                  onChange={() => setReason(name)}
                />
                {t(`tests.run.reasons.${name}`)}
              </label>
            ))}
          </fieldset>
          {reason === 'already_visible' ? <Alert>{t('tests.stop.peeking')}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="stop-details">{t('tests.run.details')}</Label>
            <Textarea
              id="stop-details"
              rows={3}
              required
              value={details}
              onChange={(event) => setDetails(event.target.value)}
            />
          </div>
          <Buttons
            label={t('tests.stop.confirm')}
            disabled={stop.isPending || !reason || details.trim() === ''}
            onCancel={() => onOpenChange(false)}
          />
        </form>
      </DialogContent>
    </Dialog>
  )
}

function Reason({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-1.5">
      <Label htmlFor="change-reason">{t('tests.dates.reason')}</Label>
      <Textarea
        id="change-reason"
        rows={2}
        required
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

export function Buttons({
  label,
  disabled,
  onCancel,
}: {
  label: string
  disabled: boolean
  onCancel: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="flex justify-end gap-2">
      <Button type="button" variant="outline" onClick={onCancel}>
        {t('common.cancel')}
      </Button>
      <Button type="submit" disabled={disabled}>
        {label}
      </Button>
    </div>
  )
}
