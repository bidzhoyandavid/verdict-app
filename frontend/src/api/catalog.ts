import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { type Json, type Payload, request } from './client'

export type Metrics = Json<'/api/v1/catalog/metrics', 'get'>
export type Metric = NonNullable<Metrics['metrics']>[number]
export type MetricCard = Json<'/api/v1/catalog/metrics/{metric_id}', 'get'>
export type MetricVersion = NonNullable<MetricCard['versions']>[number]
export type MetricIn = Payload<'/api/v1/catalog/metrics', 'post'>
export type MetricUnit = MetricIn['unit']
export type MetricType = MetricIn['metric_type']
export type MetricDirection = MetricIn['direction']
export type SqlVersionIn = Payload<'/api/v1/catalog/metrics/{metric_id}/versions', 'post'>
export type CheckRun = Json<'/api/v1/catalog/checks/{run_id}', 'get'>
export type CheckIn = Payload<'/api/v1/catalog/versions/{version_id}/checks', 'post'>

export const METRICS_KEY = ['catalog', 'metrics'] as const

/** Порядок полей формы S4b-1 — как в ТЗ. */
export const UNITS: MetricUnit[] = ['user', 'session', 'order', 'other']
export const TYPES: MetricType[] = ['proportion', 'mean', 'ratio']
export const DIRECTIONS: MetricDirection[] = ['up', 'down']

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

export function useMetrics(includeArchived = false) {
  const api = useApi()
  return useQuery({
    queryKey: [...METRICS_KEY, { includeArchived }],
    queryFn: ({ signal }) =>
      api<Metrics>(`/catalog/metrics?include_archived=${includeArchived}`, { signal }),
  })
}

export function useMetric(metricId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...METRICS_KEY, metricId],
    enabled: metricId !== null,
    queryFn: ({ signal }) => api<MetricCard>(`/catalog/metrics/${metricId}`, { signal }),
  })
}

export function useSaveMetric(metricId?: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: MetricIn) =>
      api<MetricCard>(metricId ? `/catalog/metrics/${metricId}` : '/catalog/metrics', {
        method: metricId ? 'PATCH' : 'POST',
        body,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: METRICS_KEY }),
  })
}

export function useAddVersion(metricId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: SqlVersionIn) =>
      api<MetricVersion>(`/catalog/metrics/${metricId}/versions`, { method: 'POST', body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: METRICS_KEY }),
  })
}

export function useMetricAction(action: 'accept' | 'archive') {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (metricId: string) =>
      api<MetricCard>(`/catalog/metrics/${metricId}/${action}`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: METRICS_KEY }),
  })
}

export function useStartVersionCheck(versionId: string) {
  const api = useApi()
  return useMutation({
    mutationFn: (body: CheckIn) =>
      api<CheckRun>(`/catalog/versions/${versionId}/checks`, { method: 'POST', body }),
  })
}

/**
 * Итог проверки на данных. Запрос выполняет воркер, поэтому экран
 * переспрашивает, пока проверка идёт; выше лимита компании она ждёт человека,
 * и опрос прекращается (правило 15.1).
 */
export function useCheckRun(runId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: ['catalog', 'check', runId],
    enabled: runId !== null,
    queryFn: ({ signal }) => api<CheckRun>(`/catalog/checks/${runId}`, { signal }),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'estimated' || status === 'confirmed' || status === 'running' ? 1000 : false
    },
  })
}

export function useCheckDecision(decision: 'confirm' | 'refuse') {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (runId: string) =>
      api<CheckRun>(`/catalog/checks/${runId}/${decision}`, { method: 'POST' }),
    onSuccess: (run) => queryClient.setQueryData(['catalog', 'check', run.id], run),
  })
}

export function useVerifyVersion() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (versionId: string) =>
      api<MetricVersion>(`/catalog/versions/${versionId}/verify`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: METRICS_KEY }),
  })
}
