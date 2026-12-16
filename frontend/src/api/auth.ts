import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { ApiError, type Json, type Payload, request } from './client'

export type Me = Json<'/api/v1/auth/me', 'get'>
export type InviteInfo = Json<'/api/v1/auth/invite/lookup', 'post'>
export type LoginIn = Payload<'/api/v1/auth/login', 'post'>
export type ProfileIn = Payload<'/api/v1/auth/me', 'patch'>

export const ME_KEY = ['auth', 'me'] as const

/** Язык интерфейса в запросах: тексты ошибок приходят на нём (A7). */
function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

/**
 * Кто вошёл. 401 — это «не вошёл», а не сбой: данные пустые, ошибки нет,
 * иначе каждый экран показывал бы красное вместо формы входа.
 */
export function useMe() {
  const api = useApi()
  return useQuery({
    queryKey: ME_KEY,
    queryFn: async ({ signal }) => {
      try {
        return await api<Me>('/auth/me', { signal })
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null
        throw error
      }
    },
    staleTime: 30_000,
    retry: false,
  })
}

export function useLogin() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: LoginIn) => api<Me>('/auth/login', { method: 'POST', body }),
    onSuccess: (me) => queryClient.setQueryData(ME_KEY, me),
  })
}

export function useLogout() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (everywhere: boolean = false) =>
      api<void>(everywhere ? '/auth/logout-all' : '/auth/logout', { method: 'POST' }),
    // После выхода в кеше не должно остаться ничего от прежнего пользователя.
    onSuccess: () => {
      queryClient.setQueryData(ME_KEY, null)
      queryClient.clear()
    },
  })
}

export function useUpdateProfile() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProfileIn) => api<Me>('/auth/me', { method: 'PATCH', body }),
    // Язык меняется сразу, не дожидаясь ответа: иначе интерфейс успел бы
    // переключиться, а профиль в кеше вернул бы его обратно.
    onMutate: (body) => {
      const previous = queryClient.getQueryData<Me | null>(ME_KEY)
      if (previous) queryClient.setQueryData(ME_KEY, { ...previous, ...clean(body) })
      return { previous }
    },
    onError: (_error, _body, context) => {
      queryClient.setQueryData(ME_KEY, context?.previous ?? null)
    },
    onSuccess: (me) => queryClient.setQueryData(ME_KEY, me),
  })
}

/** Пустые поля PATCH-запроса не затирают профиль в кеше. */
function clean(body: ProfileIn): Partial<Me> {
  return Object.fromEntries(
    Object.entries(body ?? {}).filter(([, value]) => value !== null && value !== undefined),
  ) as Partial<Me>
}

export function useChangePassword() {
  const api = useApi()
  return useMutation({
    mutationFn: (body: Payload<'/api/v1/auth/password/change', 'post'>) =>
      api<void>('/auth/password/change', { method: 'POST', body }),
  })
}

export function useForgotPassword() {
  const api = useApi()
  return useMutation({
    mutationFn: (email: string) =>
      api<void>('/auth/password/forgot', { method: 'POST', body: { email } }),
  })
}

export function useResetPassword() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Payload<'/api/v1/auth/password/reset', 'post'>) =>
      api<Me>('/auth/password/reset', { method: 'POST', body }),
    onSuccess: (me) => queryClient.setQueryData(ME_KEY, me),
  })
}

/** Что показать на S1b до принятия приглашения. Токен — из фрагмента ссылки. */
export function useInviteInfo(token: string) {
  const api = useApi()
  return useQuery({
    queryKey: ['auth', 'invite', token],
    queryFn: () => api<InviteInfo>('/auth/invite/lookup', { method: 'POST', body: { token } }),
    enabled: token.length > 0,
    retry: false,
    staleTime: Infinity,
  })
}

export function useAcceptInvite() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Payload<'/api/v1/auth/invite/accept', 'post'>) =>
      api<Me>('/auth/invite/accept', { method: 'POST', body }),
    onSuccess: (me) => queryClient.setQueryData(ME_KEY, me),
  })
}
