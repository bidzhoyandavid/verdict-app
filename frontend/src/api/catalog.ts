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

export type Examples = Json<'/api/v1/catalog/examples', 'get'>
export type Example = NonNullable<Examples['examples']>[number]
export type ExampleCard = Json<'/api/v1/catalog/examples/{example_id}', 'get'>
export type ExampleVersion = NonNullable<ExampleCard['versions']>[number]
export type ExampleIn = Payload<'/api/v1/catalog/examples', 'post'>
export type ExampleVersionIn = Payload<'/api/v1/catalog/examples/{example_id}/versions', 'post'>
export type Diff = Json<'/api/v1/catalog/examples/{example_id}/versions/{version_id}/diff', 'get'>

export const METRICS_KEY = ['catalog', 'metrics'] as const
export const EXAMPLES_KEY = ['catalog', 'examples'] as const

/** Что проверяем на данных: у метрики и примера пути разные, шаги — одни. */
export type CheckKind = 'metric' | 'example'

const CHECK_PREFIX: Record<CheckKind, string> = {
  metric: '/catalog/versions',
  example: '/catalog/example-versions',
}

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

/** Метрика — в вызове, а не в хуке: у новой id появляется только после сохранения. */
export function useAddVersion() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ metricId, body }: { metricId: string; body: SqlVersionIn }) =>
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

export function useStartVersionCheck(versionId: string, kind: CheckKind = 'metric') {
  const api = useApi()
  return useMutation({
    mutationFn: (body: CheckIn) =>
      api<CheckRun>(`${CHECK_PREFIX[kind]}/${versionId}/checks`, { method: 'POST', body }),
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

export function useVerifyVersion(kind: CheckKind = 'metric') {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (versionId: string) =>
      api<MetricVersion>(`${CHECK_PREFIX[kind]}/${versionId}/verify`, { method: 'POST' }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: kind === 'metric' ? METRICS_KEY : EXAMPLES_KEY }),
  })
}

export function useExamples(includeArchived = false) {
  const api = useApi()
  return useQuery({
    queryKey: [...EXAMPLES_KEY, { includeArchived }],
    queryFn: ({ signal }) =>
      api<Examples>(`/catalog/examples?include_archived=${includeArchived}`, { signal }),
  })
}

export function useExample(exampleId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...EXAMPLES_KEY, exampleId],
    enabled: exampleId !== null,
    queryFn: ({ signal }) => api<ExampleCard>(`/catalog/examples/${exampleId}`, { signal }),
  })
}

export function useCreateExample() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ExampleIn) =>
      api<ExampleCard>('/catalog/examples', { method: 'POST', body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: EXAMPLES_KEY }),
  })
}

export function useRenameExample(exampleId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (title: string) =>
      api<ExampleCard>(`/catalog/examples/${exampleId}`, { method: 'PATCH', body: { title } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: EXAMPLES_KEY }),
  })
}

export function useAddExampleVersion(exampleId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ExampleVersionIn) =>
      api<ExampleVersion>(`/catalog/examples/${exampleId}/versions`, { method: 'POST', body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: EXAMPLES_KEY }),
  })
}

/** Разницу с предыдущей версией считает сервер: экран её только показывает (S5b). */
export function useExampleDiff(exampleId: string, versionId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...EXAMPLES_KEY, exampleId, 'diff', versionId],
    enabled: versionId !== null,
    queryFn: ({ signal }) =>
      api<Diff>(`/catalog/examples/${exampleId}/versions/${versionId}/diff`, { signal }),
  })
}

export function useExampleAction(action: 'accept' | 'decline' | 'archive') {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ exampleId, reason }: { exampleId: string; reason?: string }) =>
      api<ExampleCard>(`/catalog/examples/${exampleId}/${action}`, {
        method: 'POST',
        body: action === 'decline' ? { reason: reason ?? '' } : undefined,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: EXAMPLES_KEY }),
  })
}
