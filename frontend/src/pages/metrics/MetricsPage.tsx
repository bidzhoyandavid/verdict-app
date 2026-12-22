import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'

import { ApiError } from '@/api/client'
import { type Metric, useMetricAction, useMetrics } from '@/api/catalog'
import { usePermission } from '@/app/auth/permissions'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'

import { MetricDialog, type MetricDraft } from './MetricDialog'

const NEW_METRIC: MetricDraft = {
  name: '',
  unit: 'user',
  metric_type: 'proportion',
  direction: 'up',
  definition: '',
  aliases: '',
}

/** S4. Каталог метрик: список со статусом SQL, карточка, проверка на данных. */
export function MetricsPage() {
  const { t } = useTranslation()
  const [includeArchived, setIncludeArchived] = useState(false)
  const metrics = useMetrics(includeArchived)
  const canManage = usePermission('catalog.manage')
  const canPropose = usePermission('catalog.propose')
  const accept = useMetricAction('accept')
  const archive = useMetricAction('archive')

  // Ссылка из письма «Метрике нужна проверка» (S15) открывает карточку сразу.
  const [params, setParams] = useSearchParams()
  const [openMetricId, setOpenMetricId] = useState<string | null>(() => params.get('metric'))
  const [draft, setDraft] = useState<MetricDraft | null>(null)

  if (!metrics.data) {
    return <p className="p-6 text-sm text-muted-foreground">{t('common.loading')}</p>
  }

  const found = metrics.data.metrics ?? []

  const failure = [accept.error, archive.error].find((error) => error instanceof ApiError) as
    ApiError | undefined

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="font-serif text-2xl font-semibold">{t('metrics.title')}</h1>
        {canManage || canPropose ? (
          <Button onClick={() => setDraft(NEW_METRIC)}>
            {canManage ? t('metrics.add') : t('metrics.propose')}
          </Button>
        ) : null}
      </div>

      {failure ? <Alert>{failure.message}</Alert> : null}

      {found.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('metrics.empty')}</p>
      ) : (
        <ul className="grid gap-3 lg:grid-cols-2">
          {found.map((metric) => (
            <li key={metric.id}>
              <MetricRow
                metric={metric}
                canManage={canManage}
                onOpen={() => setOpenMetricId(metric.id)}
                onEdit={() =>
                  setDraft({
                    id: metric.id,
                    name: metric.name,
                    unit: metric.unit,
                    metric_type: metric.metric_type,
                    direction: metric.direction,
                    definition: metric.definition ?? '',
                    aliases: (metric.aliases ?? []).join(', '),
                  })
                }
                onAccept={() => accept.mutate(metric.id)}
                onArchive={() => archive.mutate(metric.id)}
              />
            </li>
          ))}
        </ul>
      )}

      <label className="flex items-center gap-2 text-sm text-muted-foreground">
        <input
          type="checkbox"
          checked={includeArchived}
          onChange={(event) => setIncludeArchived(event.target.checked)}
        />
        {t('metrics.showArchived')}
      </label>

      <MetricDialog
        draft={draft}
        openMetricId={openMetricId}
        onOpenChange={(open) => {
          if (!open) {
            setDraft(null)
            setOpenMetricId(null)
            if (params.has('metric')) setParams({}, { replace: true })
          }
        }}
      />
    </div>
  )
}

function MetricRow({
  metric,
  canManage,
  onOpen,
  onEdit,
  onAccept,
  onArchive,
}: {
  metric: Metric
  canManage: boolean
  onOpen: () => void
  onEdit: () => void
  onAccept: () => void
  onArchive: () => void
}) {
  const { t } = useTranslation()
  const archived = metric.status === 'archived'

  return (
    <Card>
      <CardContent className="space-y-2 p-4">
        <div className="flex items-start justify-between gap-2">
          <div>
            <p className="font-medium">{metric.name}</p>
            <p className="text-xs text-muted-foreground">
              {t(`metrics.units.${metric.unit}`)} · {t(`metrics.types.${metric.metric_type}`)} ·{' '}
              {t(`metrics.directions.${metric.direction}`)}
            </p>
          </div>
          <span className="text-xs text-muted-foreground">
            {t(`metrics.sqlStatus.${metric.sql_status}`)}
          </span>
        </div>

        {metric.definition ? <p className="text-sm">{metric.definition}</p> : null}
        <p className="text-xs text-muted-foreground">
          {t(`metrics.status.${metric.status}`)}
          {metric.version_count > 0
            ? ` · ${t('metrics.versions', { count: metric.version_count })}`
            : ''}
        </p>

        <div className="flex flex-wrap gap-2 pt-1">
          <Button variant="outline" onClick={onOpen}>
            {t('metrics.open')}
          </Button>
          {canManage && !archived ? (
            <>
              <Button variant="outline" onClick={onEdit}>
                {t('common.edit')}
              </Button>
              {metric.status === 'proposed' ? (
                <Button variant="outline" onClick={onAccept}>
                  {t('metrics.accept')}
                </Button>
              ) : null}
              <Button variant="outline" onClick={onArchive}>
                {t('metrics.archive')}
              </Button>
            </>
          ) : null}
        </div>
      </CardContent>
    </Card>
  )
}
