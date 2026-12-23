import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError } from '@/api/client'
import {
  type CheckReport,
  type Driver,
  DRIVERS,
  useCheck,
  useSaveConnection,
  useStartCheck,
} from '@/api/warehouse'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

export interface ConnectionDraft {
  id?: string
  name: string
  driver: Driver
  host: string
  /** Строкой: пустое поле означает «порт по умолчанию для драйвера». */
  port: string
  database: string
  username: string
  options: Record<string, string>
}

/** S3. Форма подключения: поля драйвера, «Тест подключения», сохранение. */
export function ConnectionDialog({
  draft,
  onOpenChange,
}: {
  draft: ConnectionDraft | null
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  return (
    <Dialog open={draft !== null} onOpenChange={onOpenChange}>
      {draft ? (
        <DialogContent closeLabel={t('common.close')}>
          {/* Форма живёт, пока открыто окно: начальные значения берутся из draft. */}
          <ConnectionForm
            key={draft.id ?? 'new'}
            draft={draft}
            onDone={() => onOpenChange(false)}
          />
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function ConnectionForm({ draft, onDone }: { draft: ConnectionDraft; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(draft.name)
  const [driver, setDriver] = useState<Driver>(draft.driver)
  const [host, setHost] = useState(draft.host)
  const [port, setPort] = useState(draft.port)
  const [database, setDatabase] = useState(draft.database)
  const [dataset, setDataset] = useState(draft.options.dataset ?? '')
  const [username, setUsername] = useState(draft.username)
  const [secret, setSecret] = useState('')
  const [checkId, setCheckId] = useState<string | null>(null)

  const startCheck = useStartCheck()
  const check = useCheck(checkId)
  const save = useSaveConnection(draft.id)

  const report: CheckReport | undefined = check.data?.report
  const pending = startCheck.isPending || check.data?.status === 'pending'
  // Правило 15.2: сохранить можно только пройденный тест с правами на чтение.
  const maySave = check.data?.status === 'done' && report?.ok === true && report.read_only === true
  const failure = [startCheck.error, save.error].find((error) => error instanceof ApiError) as
    ApiError | undefined

  async function runCheck(event: React.FormEvent) {
    event.preventDefault()
    // Каждый тест — новая проверка: прежний результат не должен «залипать».
    setCheckId(null)
    const started = await startCheck
      .mutateAsync({
        driver,
        host,
        port: port === '' ? null : Number(port),
        database,
        username,
        secret,
        options: driver === 'bigquery' && dataset !== '' ? { dataset } : {},
      })
      .catch(() => null)
    if (started) setCheckId(started.id)
  }

  async function submit() {
    if (!checkId) return
    const saved = await save
      .mutateAsync({ name, check_id: checkId })
      .then(() => true)
      .catch(() => false)
    if (saved) onDone()
  }

  return (
    <form className="space-y-4" onSubmit={runCheck}>
      <DialogTitle>{draft.id ? t('common.edit') : t('connections.add')}</DialogTitle>
      <DialogDescription>{t('connections.saveHint')}</DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}

      <div className="space-y-1">
        <Label htmlFor="connection-name">{t('connections.name')}</Label>
        <Input
          id="connection-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          required
        />
      </div>

      <div className="space-y-1">
        <Label htmlFor="connection-driver">{t('connections.driver')}</Label>
        <select
          id="connection-driver"
          className="h-9 w-full rounded-lg border border-border bg-background px-3 text-sm"
          value={driver}
          onChange={(event) => setDriver(event.target.value as Driver)}
        >
          {DRIVERS.map((value) => (
            <option key={value} value={value}>
              {t(`connections.drivers.${value}`)}
            </option>
          ))}
        </select>
      </div>

      {driver === 'bigquery' ? (
        <>
          <div className="space-y-1">
            <Label htmlFor="connection-database">{t('connections.project')}</Label>
            <Input
              id="connection-database"
              value={database}
              onChange={(event) => setDatabase(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="connection-dataset">{t('connections.dataset')}</Label>
            <Input
              id="connection-dataset"
              value={dataset}
              onChange={(event) => setDataset(event.target.value)}
              aria-describedby="connection-dataset-hint"
            />
            <p id="connection-dataset-hint" className="text-xs text-muted-foreground">
              {t('connections.datasetHint')}
            </p>
          </div>
          <div className="space-y-1">
            <Label htmlFor="connection-secret">{t('connections.secretKey')}</Label>
            <Textarea
              id="connection-secret"
              rows={4}
              value={secret}
              onChange={(event) => setSecret(event.target.value)}
            />
          </div>
        </>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
            <div className="space-y-1">
              <Label htmlFor="connection-host">{t('connections.host')}</Label>
              <Input
                id="connection-host"
                value={host}
                onChange={(event) => setHost(event.target.value)}
                required
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="connection-port">{t('connections.port')}</Label>
              <Input
                id="connection-port"
                inputMode="numeric"
                value={port}
                onChange={(event) => setPort(event.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label htmlFor="connection-database">{t('connections.database')}</Label>
            <Input
              id="connection-database"
              value={database}
              onChange={(event) => setDatabase(event.target.value)}
              required
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="connection-username">{t('connections.username')}</Label>
            <Input
              id="connection-username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              required
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="connection-secret">{t('connections.secret')}</Label>
            <Input
              id="connection-secret"
              type="password"
              value={secret}
              onChange={(event) => setSecret(event.target.value)}
            />
            {draft.id ? (
              <p className="text-xs text-muted-foreground">{t('connections.secretKept')}</p>
            ) : null}
          </div>
        </>
      )}

      {report ? <CheckResult report={report} pending={pending} /> : null}

      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone}>
          {t('common.cancel')}
        </Button>
        <Button type="submit" variant="outline" disabled={pending}>
          {pending ? t('connections.testing') : t('connections.test')}
        </Button>
        <Button type="button" onClick={submit} disabled={!maySave || save.isPending}>
          {t('connections.save')}
        </Button>
      </div>
    </form>
  )
}

/** Результат теста: соединение, права, число схем и таблиц, предупреждения. */
function CheckResult({ report, pending }: { report: CheckReport; pending: boolean }) {
  const { t } = useTranslation()
  if (pending) return <p className="text-sm text-muted-foreground">{t('connections.testing')}</p>
  return (
    <div className="space-y-1 rounded-lg border border-border p-3 text-sm">
      <p className="font-medium">
        {report.ok ? t('connections.report.ok') : t('connections.report.failed')}
        {report.server_version ? ` · ${report.server_version}` : ''}
      </p>
      {report.ok ? (
        <>
          <p className={report.read_only ? 'text-muted-foreground' : 'text-destructive'}>
            {report.read_only ? t('connections.report.readOnly') : t('connections.report.writable')}
          </p>
          <p className="text-muted-foreground">
            {t('connections.report.counts', {
              schemas: report.schemas,
              tables: report.tables,
            })}
          </p>
        </>
      ) : null}
      {report.warnings && report.warnings.length > 0 ? (
        <div>
          <p className="text-muted-foreground">{t('connections.report.warnings')}</p>
          <ul className="list-disc pl-5 text-muted-foreground">
            {report.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {report.error ? <p className="text-destructive">{report.error}</p> : null}
    </div>
  )
}
