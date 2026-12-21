import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import { type Run, useLaunch } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { addDays, formatDay } from '@/lib/days'

/** «Отметить запуск» (S16 → S10): дата факта. Остановку считает срок плана. */
export function LaunchDialog({
  testId,
  run,
  dirty,
  onOpenChange,
}: {
  testId: string
  run: Run
  /** В задаче есть несохранённое: после запуска её уже не поправить. */
  dirty: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t, i18n } = useTranslation()
  const launch = useLaunch(testId)
  const [startedOn, setStartedOn] = useState(run.today)
  const [plannedStop, setPlannedStop] = useState('')
  const failure = launch.error instanceof ApiError ? launch.error : null
  const days = run.duration_days

  function send(event: React.FormEvent) {
    event.preventDefault()
    // После запуска этот адрес показывает S10: окно закроется вместе с экраном.
    launch.mutate({ started_on: startedOn, planned_stop: days === null ? plannedStop : null })
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent closeLabel={t('common.close')}>
        <DialogTitle>{t('tests.launch.title')}</DialogTitle>
        <DialogDescription>{t('tests.launch.hint')}</DialogDescription>
        <form className="mt-4 space-y-4" onSubmit={send}>
          {failure ? <Alert>{failure.message}</Alert> : null}
          {dirty ? <Alert>{t('tests.launch.unsaved')}</Alert> : null}
          <div className="space-y-1.5">
            <Label htmlFor="started-on">{t('tests.launch.startedOn')}</Label>
            <Input
              id="started-on"
              type="date"
              required
              max={run.today}
              value={startedOn}
              onChange={(event) => setStartedOn(event.target.value)}
            />
          </div>
          {days === null ? (
            <div className="space-y-1.5">
              <Label htmlFor="planned-stop">{t('tests.launch.plannedStop')}</Label>
              <Input
                id="planned-stop"
                type="date"
                required
                min={startedOn ? addDays(startedOn, 1) : undefined}
                value={plannedStop}
                onChange={(event) => setPlannedStop(event.target.value)}
              />
              <p className="text-xs text-muted-foreground">{t('tests.launch.noDuration')}</p>
            </div>
          ) : startedOn ? (
            <p className="text-sm">
              {t('tests.launch.willStop', {
                date: formatDay(addDays(startedOn, days), i18n.language),
                days,
              })}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t('common.cancel')}
            </Button>
            <Button type="submit" disabled={launch.isPending || dirty}>
              {t('tests.launch.confirm')}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
