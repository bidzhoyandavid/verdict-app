import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  type CheckKind,
  useCheckDecision,
  useCheckRun,
  useStartVersionCheck,
  useVerifyVersion,
} from '@/api/catalog'
import { ApiError } from '@/api/client'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { formatBytes, formatNumber } from '@/lib/numbers'

/**
 * S4b-2 и S5b. Проверка на данных в два шага: сначала оценка и сравнение с
 * лимитом компании (правило 15.1), потом выполнение воркером и агрегаты. Строк
 * данных экран не показывает — их нет и в ответе API (ТЗ 9).
 *
 * Один компонент на метрику и пример: шаги одни и те же, различаются только
 * пути API, и это разница в одном слове (`kind`), а не в экране.
 */
export function DataCheck({
  versionId,
  kind,
  onClose,
}: {
  versionId: string
  kind: CheckKind
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const [runId, setRunId] = useState<string | null>(null)
  const [experiment, setExperiment] = useState('')
  const [exposure, setExposure] = useState('')

  const start = useStartVersionCheck(versionId, kind)
  const run = useCheckRun(runId)
  const confirm = useCheckDecision('confirm')
  const refuse = useCheckDecision('refuse')
  const verify = useVerifyVersion(kind)
  const canConfirm = usePermission('connections.manage')
  const canVerify = usePermission('catalog.verify')

  const current = run.data ?? start.data
  const failure = [start.error, confirm.error, refuse.error, verify.error].find(
    (error) => error instanceof ApiError,
  ) as ApiError | undefined

  function shown(key: string, value: unknown): string {
    if (key === 'metric_type') return t(`metrics.types.${String(value)}`)
    return typeof value === 'number' ? formatNumber(value, i18n.language) : String(value)
  }

  function runCheck() {
    // mutate, а не mutateAsync: отказ сервера показывается в `failure`, а не
    // улетает необработанным промисом.
    start.mutate({ experiment, exposure }, { onSuccess: (started) => setRunId(started.id) })
  }

  return (
    <section className="space-y-3 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium">{t('metrics.checkTitle')}</p>
        <Button variant="outline" onClick={onClose}>
          {t('common.close')}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{t('metrics.checkHint')}</p>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <div className="grid gap-2 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor="check-experiment">{t('metrics.experiment')}</Label>
          <Input
            id="check-experiment"
            value={experiment}
            onChange={(event) => setExperiment(event.target.value)}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="check-exposure">{t('metrics.exposure')}</Label>
          <Input
            id="check-exposure"
            value={exposure}
            onChange={(event) => setExposure(event.target.value)}
          />
        </div>
      </div>

      <Button onClick={runCheck} disabled={start.isPending}>
        {t('metrics.runCheck')}
      </Button>

      {current ? (
        <div className="space-y-2 text-sm">
          <p className="text-xs text-muted-foreground">
            {t('metrics.estimate')}:{' '}
            {current.estimate_rows !== null && current.estimate_rows !== undefined
              ? t('metrics.estimateRows', { count: current.estimate_rows })
              : '—'}
            {current.estimate_bytes
              ? ` · ${t('metrics.estimateBytes', { size: formatBytes(current.estimate_bytes, i18n.language) })}`
              : ''}
          </p>

          {current.status === 'needs_confirmation' ? (
            <div className="space-y-2">
              <Alert>{t('metrics.overLimit')}</Alert>
              {canConfirm ? (
                <div className="flex gap-2">
                  <Button onClick={() => confirm.mutate(current.id)}>{t('metrics.confirm')}</Button>
                  <Button variant="outline" onClick={() => refuse.mutate(current.id)}>
                    {t('metrics.refuse')}
                  </Button>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">{t('metrics.needsApprover')}</p>
              )}
            </div>
          ) : null}

          {current.status === 'refused' || current.status === 'failed' ? (
            <Alert>
              {t('metrics.checkFailed', { code: current.error_message || current.error_code })}
            </Alert>
          ) : null}

          {current.status === 'done' ? (
            <div className="space-y-1">
              <p className="font-medium">{t('metrics.checkDone')}</p>
              <ul className="text-xs text-muted-foreground">
                {Object.entries(current.result_aggregates ?? {}).map(([key, value]) => (
                  <li key={key}>
                    {t(`metrics.aggregates.${key}`, { defaultValue: key })}: {shown(key, value)}
                  </li>
                ))}
              </ul>
              {canVerify ? (
                <Button
                  className="mt-2"
                  onClick={() => verify.mutate(versionId)}
                  disabled={verify.isPending}
                >
                  {t('metrics.verify')}
                </Button>
              ) : (
                <p className="text-xs text-muted-foreground">{t('metrics.verifyAnalystOnly')}</p>
              )}
              {verify.isSuccess ? <p className="text-xs">{t('metrics.verifiedNow')}</p> : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
