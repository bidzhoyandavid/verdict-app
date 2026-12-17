import { QueryClient } from '@tanstack/react-query'

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // Состояние сервера — только TanStack Query (tech-spec 9); минута свежести
      // достаточна для справочников, мутации инвалидируют явно.
      queries: { staleTime: 60_000, refetchOnWindowFocus: false },
    },
  })
}
