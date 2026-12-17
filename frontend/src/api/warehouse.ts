import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { type Json, type Payload, request } from './client'

export type Connections = Json<'/api/v1/warehouse/connections', 'get'>
export type Connection = Connections['connections'][number]
export type Driver = Connection['driver']
export type Check = Json<'/api/v1/warehouse/checks/{check_id}', 'get'>
export type CheckReport = Check['report']
export type CatalogTable = NonNullable<CheckReport['catalog']>[number]
export type CheckIn = Payload<'/api/v1/warehouse/checks', 'post'>
export type VisibleTables = Json<'/api/v1/warehouse/connections/{connection_id}/tables', 'get'>
export type VisibleTable = VisibleTables['tables'][number]
export type Limits = Json<'/api/v1/warehouse/limits', 'get'>

export const CONNECTIONS_KEY = ['warehouse', 'connections'] as const
export const LIMITS_KEY = ['warehouse', 'limits'] as const
export const TABLES_KEY = ['warehouse', 'tables'] as const

/** Драйверы MVP; порядок — как в списке на S3. */
export const DRIVERS: Driver[] = ['postgres', 'clickhouse', 'bigquery']

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

export function useConnections() {
  const api = useApi()
  return useQuery({
    queryKey: CONNECTIONS_KEY,
    queryFn: ({ signal }) => api<Connections>('/warehouse/connections', { signal }),
  })
}

export function useLimits() {
  const api = useApi()
  return useQuery({
    queryKey: LIMITS_KEY,
    queryFn: ({ signal }) => api<Limits>('/warehouse/limits', { signal }),
  })
}

export function useSetLimits() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Limits) => api<Limits>('/warehouse/limits', { method: 'PUT', body }),
    onSuccess: (limits) => queryClient.setQueryData(LIMITS_KEY, limits),
  })
}

export function useStartCheck() {
  const api = useApi()
  return useMutation({
    mutationFn: (body: CheckIn) => api<Check>('/warehouse/checks', { method: 'POST', body }),
  })
}

/**
 * Результат «Теста подключения». Тест выполняет воркер, поэтому экран
 * переспрашивает, пока проверка не закончится; `enabled` включает опрос.
 */
export function useCheck(checkId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: ['warehouse', 'check', checkId],
    enabled: checkId !== null,
    queryFn: ({ signal }) => api<Check>(`/warehouse/checks/${checkId}`, { signal }),
    refetchInterval: (query) => (query.state.data?.status === 'pending' ? 1000 : false),
  })
}

export function useSaveConnection(connectionId?: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: { name: string; check_id: string }) =>
      api<Connection>(
        connectionId ? `/warehouse/connections/${connectionId}` : '/warehouse/connections',
        { method: connectionId ? 'PATCH' : 'POST', body },
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: CONNECTIONS_KEY }),
  })
}

export function useRevokeConnection() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (connectionId: string) =>
      api<Connection>(`/warehouse/connections/${connectionId}/revoke`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: CONNECTIONS_KEY }),
  })
}

export function useVisibleTables(connectionId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...TABLES_KEY, connectionId],
    enabled: connectionId !== null,
    queryFn: ({ signal }) =>
      api<VisibleTables>(`/warehouse/connections/${connectionId}/tables`, { signal }),
  })
}

export function useSetVisibleTables(connectionId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (tables: VisibleTable[]) =>
      api<VisibleTables>(`/warehouse/connections/${connectionId}/tables`, {
        method: 'PUT',
        body: { tables },
      }),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: [...TABLES_KEY, connectionId] }),
        queryClient.invalidateQueries({ queryKey: CONNECTIONS_KEY }),
      ])
    },
  })
}
