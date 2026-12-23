import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import {
  DIRECTIONS,
  type MetricDirection,
  type MetricType,
  type MetricUnit,
  TYPES,
  UNITS,
  useAddVersion,
  useMetric,
  useSaveMetric,
} from '@/api/catalog'
import { ApiError } from '@/api/client'
import { useConnections } from '@/api/warehouse'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { DataCheck } from '@/pages/catalog/DataCheck'

import { SqlExample } from './SqlExample'

export interface MetricDraft {
  id?: string
  name: string
  unit: MetricUnit
  metric_type: MetricType
  direction: MetricDirection
  definition: string
  /** Синонимы через запятую: так их вводят, так и показываем. */
  aliases: string
}

/** S4b. Форма метрики и её карточка: версии SQL и проверка на данных. */
export function MetricDialog({
  draft,
  openMetricId,
  onOpenChange,
}: {
  draft: MetricDraft | null
  openMetricId: string | null
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation()
  const open = draft !== null || openMetricId !== null
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogContent closeLabel={t('common.close')}>
          {draft ? (
            <MetricForm key={draft.id ?? 'new'} draft={draft} onDone={() => onOpenChange(false)} />
          ) : (
            <MetricCardView metricId={openMetricId as string} />
          )}
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

function versionOf(sql: string, connectionId: string | undefined) {
  return {
    sql,
    connection_id: connectionId ?? null,
    // Без подключения диалект нужно указать явно (особое состояние S4).
    dialect: connectionId ? '' : 'postgres',
  }
}

function MetricForm({ draft, onDone }: { draft: MetricDraft; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(draft.name)
  const [unit, setUnit] = useState<MetricUnit>(draft.unit)
  const [metricType, setMetricType] = useState<MetricType>(draft.metric_type)
  const [direction, setDirection] = useState<MetricDirection>(draft.direction)
  const [definition, setDefinition] = useState(draft.definition)
  const [aliases, setAliases] = useState(draft.aliases)
  const canManage = usePermission('catalog.manage')

  // SQL — сразу при создании; у заведённой метрики он живёт в версиях карточки.
  const withSql = canManage && draft.id === undefined
  const [sql, setSql] = useState('')
  const connections = useConnections()
  const addVersion = useAddVersion()
  // Метрика уже создана, а SQL не принят: повтор правит её, а не заводит вторую.
  const [createdId, setCreatedId] = useState<string | null>(null)

  const save = useSaveMetric(draft.id ?? createdId ?? undefined)
  const failure = save.error instanceof ApiError ? save.error : null
  const sqlFailure = addVersion.error instanceof ApiError ? addVersion.error : null

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    // Отказ сервера показывается в `failure`, а не улетает необработанным промисом.
    const saved = await save
      .mutateAsync({
        name,
        unit,
        metric_type: metricType,
        direction,
        definition,
        aliases: aliases
          .split(',')
          .map((alias) => alias.trim())
          .filter((alias) => alias !== ''),
      })
      .catch(() => null)
    if (!saved) return
    if (withSql && sql.trim() !== '') {
      setCreatedId(saved.id)
      const connection = connections.data?.connections?.find((item) => item.status === 'active')
      const version = await addVersion
        .mutateAsync({ metricId: saved.id, body: versionOf(sql, connection?.id) })
        .catch(() => null)
      if (!version) return
    }
    onDone()
  }

  return (
    <form className="space-y-4" onSubmit={submit}>
      <DialogTitle>{draft.id ? t('metrics.editTitle') : t('metrics.newTitle')}</DialogTitle>
      <DialogDescription>
        {canManage ? t('metrics.formHint') : t('metrics.proposeHint')}
      </DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}
      {sqlFailure ? (
        <Alert>{t('metrics.sqlNotSaved', { reason: sqlFailure.message })}</Alert>
      ) : null}

      <div className="space-y-2">
        <Label htmlFor="metric-name">{t('metrics.name')}</Label>
        <Input
          id="metric-name"
          value={name}
          required
          onChange={(event) => setName(event.target.value)}
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <Choice
          id="metric-unit"
          label={t('metrics.unit')}
          value={unit}
          options={UNITS}
          prefix="metrics.units"
          onChange={(value) => setUnit(value as MetricUnit)}
        />
        <Choice
          id="metric-type"
          label={t('metrics.type')}
          value={metricType}
          options={TYPES}
          prefix="metrics.types"
          onChange={(value) => setMetricType(value as MetricType)}
        />
        <Choice
          id="metric-direction"
          label={t('metrics.direction')}
          value={direction}
          options={DIRECTIONS}
          prefix="metrics.directions"
          onChange={(value) => setDirection(value as MetricDirection)}
        />
      </div>

      <div className="space-y-2">
        <Label htmlFor="metric-definition">{t('metrics.definition')}</Label>
        <Textarea
          id="metric-definition"
          value={definition}
          required
          onChange={(event) => setDefinition(event.target.value)}
        />
      </div>

      <div className="space-y-2">
        <Label htmlFor="metric-aliases">{t('metrics.aliases')}</Label>
        <Input
          id="metric-aliases"
          value={aliases}
          onChange={(event) => setAliases(event.target.value)}
        />
      </div>

      {withSql ? (
        <div className="space-y-2">
          <Label htmlFor="metric-sql">{t('metrics.sqlOptional')}</Label>
          <Textarea
            id="metric-sql"
            value={sql}
            rows={6}
            className="font-mono text-xs"
            onChange={(event) => setSql(event.target.value)}
            aria-describedby="metric-sql-contract"
          />
          <p id="metric-sql-contract" className="text-xs text-muted-foreground">
            {t('metrics.sqlContract')}
          </p>
          <SqlExample type={metricType} onInsert={setSql} />
        </div>
      ) : null}

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone}>
          {t('common.cancel')}
        </Button>
        <Button type="submit" disabled={save.isPending || addVersion.isPending}>
          {t('common.save')}
        </Button>
      </div>
    </form>
  )
}

function Choice({
  id,
  label,
  value,
  options,
  prefix,
  onChange,
}: {
  id: string
  label: string
  value: string
  options: readonly string[]
  prefix: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <select
        id={id}
        className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map((option) => (
          <option key={option} value={option}>
            {t(`${prefix}.${option}`)}
          </option>
        ))}
      </select>
    </div>
  )
}

/** Карточка метрики: версии SQL, новая версия, проверка на данных (S4b). */
function MetricCardView({ metricId }: { metricId: string }) {
  const { t } = useTranslation()
  const card = useMetric(metricId)
  const connections = useConnections()
  const canManage = usePermission('catalog.manage')
  const addVersion = useAddVersion()

  const [sql, setSql] = useState('')
  const [connectionId, setConnectionId] = useState('')
  const [checking, setChecking] = useState<string | null>(null)

  if (!card.data) {
    return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const active = (connections.data?.connections ?? []).filter(
    (connection) => connection.status === 'active',
  )
  const versions = card.data.versions ?? []
  const latest = versions[0]
  const failure = addVersion.error instanceof ApiError ? addVersion.error : null

  function saveSql(event: React.FormEvent) {
    event.preventDefault()
    const chosen = connectionId || active[0]?.id
    addVersion.mutate({ metricId, body: versionOf(sql, chosen) }, { onSuccess: () => setSql('') })
  }

  return (
    <div className="space-y-4">
      <DialogTitle>{card.data.name}</DialogTitle>
      <DialogDescription>
        {t(`metrics.sqlStatus.${card.data.sql_status}`)} · {t(`metrics.units.${card.data.unit}`)} ·{' '}
        {t(`metrics.types.${card.data.metric_type}`)}
      </DialogDescription>

      {failure ? <Alert>{failure.message}</Alert> : null}

      {active.length === 0 ? <Alert>{t('metrics.noConnection')}</Alert> : null}

      {versions.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('metrics.noSql')}</p>
      ) : (
        <ul className="space-y-3">
          {versions.map((version) => (
            <li key={version.id} className="rounded-md border p-3">
              <div className="flex items-center justify-between gap-2">
                <p className="text-sm font-medium">
                  {t('metrics.version', { number: version.number })}
                </p>
                <span className="text-xs text-muted-foreground">
                  {version.verified_at ? t('metrics.verified') : t('metrics.needsCheck')}
                </span>
              </div>
              <pre className="mt-2 overflow-x-auto whitespace-pre-wrap text-xs">{version.sql}</pre>
              {version.params && version.params.length > 0 ? (
                <p className="mt-1 text-xs text-muted-foreground">
                  {t('metrics.params')}: {version.params.join(', ')}
                </p>
              ) : null}
              {canManage && version.id === latest?.id ? (
                <Button className="mt-2" variant="outline" onClick={() => setChecking(version.id)}>
                  {t('metrics.check')}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {checking ? (
        <DataCheck versionId={checking} kind="metric" onClose={() => setChecking(null)} />
      ) : null}

      {canManage ? (
        <form className="space-y-2" onSubmit={saveSql}>
          <Label htmlFor="metric-sql">{t('metrics.sql')}</Label>
          <Textarea
            id="metric-sql"
            value={sql}
            required
            rows={4}
            onChange={(event) => setSql(event.target.value)}
            aria-describedby="metric-sql-contract"
          />
          <p id="metric-sql-contract" className="text-xs text-muted-foreground">
            {t('metrics.sqlContract')}
          </p>
          <SqlExample type={card.data.metric_type} onInsert={setSql} />
          {active.length > 1 ? (
            <select
              aria-label={t('metrics.connection')}
              className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
              value={connectionId}
              onChange={(event) => setConnectionId(event.target.value)}
            >
              {active.map((connection) => (
                <option key={connection.id} value={connection.id}>
                  {connection.name}
                </option>
              ))}
            </select>
          ) : null}
          <div className="flex justify-end">
            <Button type="submit" disabled={addVersion.isPending}>
              {t('metrics.saveSql')}
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  )
}
