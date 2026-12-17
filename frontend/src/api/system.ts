import { useQuery } from '@tanstack/react-query'

/** Ответ GET /ready (backend: modules/system/schemas.py). С этапа 1 типы генерируются из OpenAPI. */
export interface Readiness {
  status: 'ready' | 'not_ready'
  version: string
  checks: Record<string, { ok: boolean; reason: string }>
}

export async function fetchReadiness(signal?: AbortSignal): Promise<Readiness> {
  const response = await fetch('/ready', { signal, headers: { accept: 'application/json' } })
  // 503 — штатный ответ «не готов» с телом; ошибка — только если тела нет.
  if (!response.ok && response.status !== 503) {
    throw new Error(`ready: HTTP ${response.status}`)
  }
  return (await response.json()) as Readiness
}

export function useReadiness() {
  return useQuery({
    queryKey: ['system', 'ready'],
    queryFn: ({ signal }) => fetchReadiness(signal),
    refetchInterval: 30_000,
    retry: false,
  })
}
