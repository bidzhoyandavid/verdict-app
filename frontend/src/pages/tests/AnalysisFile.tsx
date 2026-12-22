import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { type ColumnMap, type Dataset, useMapDataset, useUploadDataset } from '@/api/analysis'
import { useMetrics } from '@/api/catalog'
import { ApiError } from '@/api/client'
import type { TestCard } from '@/api/tests'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

type Draft = {
  unit_id: string
  variant: string
  // День необязателен: с ним строки файла — единица × день, и отчёт рисует динамику.
  day: string
  segments: Record<string, string>
  metrics: Record<string, { value?: string; numerator?: string; denominator?: string }>
}

const EMPTY: Draft = { unit_id: '', variant: '', day: '', segments: {}, metrics: {} }

/**
 * Источник «файл» (S11a): загрузить CSV или Parquet со строкой на единицу и
 * сказать, какая колонка что значит. Колонки проверяет сервер против плана:
 * метрики и срезы — только из него.
 */
export function FileSource({
  test,
  pending,
  onStart,
}: {
  test: TestCard
  pending: boolean
  onStart: (datasetId: string) => void
}) {
  const { t } = useTranslation()
  const upload = useUploadDataset(test.id)
  const map = useMapDataset(test.id)
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [draft, setDraft] = useState<Draft>({ ...EMPTY })
  const metrics = useMetrics(true)
  const failure = [upload.error, map.error].find((error) => error instanceof ApiError)

  const compared = test.plan?.analysis?.metrics ?? []
  const segments = ((test.plan?.plan as { segment_columns?: string[] } | undefined)
    ?.segment_columns ?? []) as string[]
  const nameOf = (id: string) =>
    metrics.data?.metrics?.find((metric) => metric.id === id)?.name ?? id
  const columns = dataset?.columns.map((column) => column.name) ?? []
  const mapped = Boolean(dataset && Object.keys(dataset.column_map ?? {}).length)

  const choose = (file: File | undefined) => {
    if (!file) return
    upload.mutate(file, {
      onSuccess: (found) => {
        setDataset(found as Dataset)
        setDraft({ ...EMPTY })
      },
    })
  }

  const select = (label: string, value: string, onChange: (value: string) => void) => (
    <label className="flex items-center justify-between gap-2 text-sm">
      <span>{label}</span>
      <select
        className="h-8 rounded-md border bg-background px-2 font-mono text-xs"
        value={value}
        aria-label={label}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">—</option>
        {columns.map((column) => (
          <option key={column} value={column}>
            {column}
          </option>
        ))}
      </select>
    </label>
  )

  const metricParts = (type: string) =>
    type === 'ratio' ? (['numerator', 'denominator'] as const) : (['value'] as const)
  const ready =
    Boolean(draft.unit_id && draft.variant) &&
    compared.every((metric) =>
      metricParts(metric.metric_type).every((part) => draft.metrics[metric.metric_id]?.[part]),
    )

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">{t('tests.analysis.file.hint')}</p>
      <input
        type="file"
        accept=".csv,.parquet"
        aria-label={t('tests.analysis.file.choose')}
        disabled={upload.isPending}
        onChange={(event) => choose(event.target.files?.[0])}
      />
      {failure ? <Alert>{failure.message}</Alert> : null}
      {upload.isPending ? (
        <p className="text-sm text-muted-foreground">{t('tests.analysis.file.uploading')}</p>
      ) : null}

      {dataset ? (
        <div
          className="space-y-2 rounded-md border p-3"
          aria-label={t('tests.analysis.file.columns')}
        >
          <p className="text-xs text-muted-foreground">
            {t('tests.analysis.file.loaded', { name: dataset.filename, rows: dataset.rows })}
          </p>
          {select(t('tests.analysis.file.unit'), draft.unit_id, (value) =>
            setDraft({ ...draft, unit_id: value }),
          )}
          {select(t('tests.analysis.file.variant'), draft.variant, (value) =>
            setDraft({ ...draft, variant: value }),
          )}
          {select(t('tests.analysis.file.day'), draft.day, (value) =>
            setDraft({ ...draft, day: value }),
          )}
          {compared.flatMap((metric) =>
            metricParts(metric.metric_type).map((part) => (
              <div key={`${metric.metric_id}-${part}`}>
                {select(
                  `${nameOf(metric.metric_id)}${part === 'value' ? '' : ` · ${t(`tests.analysis.file.${part}`)}`}`,
                  draft.metrics[metric.metric_id]?.[part] ?? '',
                  (value) =>
                    setDraft({
                      ...draft,
                      metrics: {
                        ...draft.metrics,
                        [metric.metric_id]: { ...draft.metrics[metric.metric_id], [part]: value },
                      },
                    }),
                )}
              </div>
            )),
          )}
          {segments.map((segment) => (
            <div key={segment}>
              {select(
                t('tests.analysis.file.segment', { name: segment }),
                draft.segments[segment] ?? '',
                (value) =>
                  setDraft({ ...draft, segments: { ...draft.segments, [segment]: value } }),
              )}
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              disabled={!ready || map.isPending}
              onClick={() =>
                map.mutate(
                  {
                    datasetId: dataset.id,
                    map: {
                      ...draft,
                      day: draft.day || null,
                      // Пустой выбор среза — «в файле его нет»: сервер это и проверит.
                      segments: Object.fromEntries(
                        Object.entries(draft.segments).filter(([, column]) => column),
                      ),
                    } as ColumnMap,
                  },
                  { onSuccess: (found) => setDataset(found as Dataset) },
                )
              }
            >
              {t('tests.analysis.file.check')}
            </Button>
            <Button disabled={!mapped || pending} onClick={() => onStart(dataset.id)}>
              {t('tests.analysis.startButton')}
            </Button>
          </div>
          {mapped ? (
            <p className="text-xs text-muted-foreground">{t('tests.analysis.file.mapped')}</p>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
