import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { request } from './client'
import type { components } from './schema'
import { TESTS_KEY } from './tests'

export type AnalysisRun = components['schemas']['AnalysisRunOut']
export type AnalysisStatus = AnalysisRun['status']
export type AnalysisMetric = AnalysisRun['metrics'][number]
export type Dataset = components['schemas']['DatasetOut']
export type ColumnMap = components['schemas']['ColumnMapIn']

/** Отклонение от плана (правило 15.5): тип из закрытого списка, параметры и влияние. */
export interface Deviation {
  type: 'window' | 'exclude_segment_values' | 'outliers' | 'add_segment' | 'sql_edit'
  instruction?: string
  drop_first_days?: number
  drop_last_days?: number
  segment?: string
  values?: string[]
  metric_id?: string | null
  upper_q?: number
  column?: string
  sql?: string
  sql_before?: string
  impact?: Record<string, unknown>
}

export interface Question {
  id: string
  code: string
  options: string[]
  answer: string | null
  facts?: Record<string, unknown>
}

export interface Step {
  name: string
  status: 'running' | 'done' | 'failed'
  details?: Record<string, unknown>
}

/** Прогон, который ещё не закончен: второй у теста не заводится. */
export const ACTIVE = new Set<AnalysisStatus>([
  'draft',
  'awaiting_confirmation',
  'queued',
  'running',
  'waiting_answer',
])
/** Прогон в работе у воркера: экран спрашивает, пока он не закончит. */
const WORKING = new Set<AnalysisStatus>(['queued', 'running'])

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

const runsKey = (testId: string) => [...TESTS_KEY, testId, 'analysis'] as const

/** Прогоны теста, сверху последний. Опрос — пока последний в работе. */
export function useAnalysisRuns(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: runsKey(testId),
    queryFn: ({ signal }) => api<AnalysisRun[]>(`/tests/${testId}/analysis`, { signal }),
    refetchInterval: (query) => {
      const last = query.state.data?.[0]
      return last && WORKING.has(last.status) ? 1500 : false
    },
  })
}

/**
 * Действие над прогоном. Перечитываем и прогоны, и тест: старт и завершение
 * меняют статус теста, а отклонения от ассистента приходят в тот же список.
 */
function useAction<In>(
  testId: string,
  call: (api: ReturnType<typeof useApi>, input: In) => Promise<unknown>,
) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (input: In) => call(api, input),
    onSettled: () => {
      // Весь тест: статус, прогоны, датасеты; доска тестов тоже знает статус.
      void queryClient.invalidateQueries({ queryKey: [...TESTS_KEY, testId] })
      void queryClient.invalidateQueries({ queryKey: [...TESTS_KEY, 'board'] })
    },
  })
}

export function useStartAnalysis(testId: string) {
  return useAction<{ source: 'warehouse' | 'file'; dataset_id?: string }>(testId, (api, body) =>
    api(`/tests/${testId}/analysis`, { method: 'POST', body }),
  )
}

export function useRunAction(testId: string, action: 'launch' | 'confirm' | 'cancel') {
  return useAction<string>(testId, (api, runId) =>
    api(`/tests/${testId}/analysis/${runId}/${action}`, { method: 'POST' }),
  )
}

export function useSetDeviations(testId: string) {
  return useAction<{ runId: string; deviations: Deviation[] }>(
    testId,
    (api, { runId, deviations }) =>
      api(`/tests/${testId}/analysis/${runId}/deviations`, {
        method: 'PUT',
        // Влияние и прежний SQL считает сервер: обратно уходят только параметры.
        body: {
          deviations: deviations.map(({ impact: _impact, sql_before: _before, ...rest }) => rest),
        },
      }),
  )
}

export function useAnswer(testId: string) {
  return useAction<{ runId: string; answers: Record<string, string> }>(
    testId,
    (api, { runId, answers }) =>
      api(`/tests/${testId}/analysis/${runId}/answers`, { method: 'POST', body: { answers } }),
  )
}

export function useConfirmAnalysisQuery(testId: string) {
  return useAction<{ runId: string; queryId: string }>(testId, (api, { runId, queryId }) =>
    api(`/tests/${testId}/analysis/${runId}/queries/${queryId}/confirm`, { method: 'POST' }),
  )
}

// --- файл-источник ----------------------------------------------------------------------

export function useUploadDataset(testId: string) {
  return useAction<File>(testId, (api, file) => {
    const form = new FormData()
    form.append('file', file)
    return api<Dataset>(`/tests/${testId}/datasets`, { method: 'POST', body: form })
  })
}

export function useDatasets(testId: string, enabled: boolean) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'datasets'],
    queryFn: ({ signal }) => api<Dataset[]>(`/tests/${testId}/datasets`, { signal }),
    enabled,
  })
}

export function useMapDataset(testId: string) {
  return useAction<{ datasetId: string; map: ColumnMap }>(testId, (api, { datasetId, map }) =>
    api(`/tests/${testId}/datasets/${datasetId}/mapping`, { method: 'PUT', body: map }),
  )
}
