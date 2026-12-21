import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { type Json, type Payload, request } from './client'

export type Company = Json<'/api/v1/company', 'get'>
export type CompanyContext = Payload<'/api/v1/company/context', 'put'>
export type CompanyTimezoneIn = Payload<'/api/v1/company/timezone', 'put'>
export type Members = Json<'/api/v1/members', 'get'>
export type Member = Members['members'][number]
export type MemberState = Member['state']
export type Role = Member['role']
export type InviteIn = Payload<'/api/v1/members/invite', 'post'>
export type Teams = Json<'/api/v1/teams', 'get'>
export type Team = Teams['teams'][number]
export type TeamDetail = Json<'/api/v1/teams/{team_id}', 'get'>
export type TeamIn = Payload<'/api/v1/teams', 'post'>
export type TeamUpdateIn = Payload<'/api/v1/teams/{team_id}', 'patch'>
export type MemberUpdateIn = Payload<'/api/v1/members/{user_id}', 'patch'>

export const COMPANY_KEY = ['org', 'company'] as const
export const MEMBERS_KEY = ['org', 'members'] as const
export const TEAMS_KEY = ['org', 'teams'] as const

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

/** После изменения участников или команд пересчитываются обе таблицы S2. */
function useRefresh() {
  const queryClient = useQueryClient()
  return async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: MEMBERS_KEY }),
      queryClient.invalidateQueries({ queryKey: TEAMS_KEY }),
    ])
  }
}

export function useCompany() {
  const api = useApi()
  return useQuery({
    queryKey: COMPANY_KEY,
    queryFn: ({ signal }) => api<Company>('/company', { signal }),
  })
}

export function useUpdateContext() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CompanyContext) => api<Company>('/company/context', { method: 'PUT', body }),
    onSuccess: (company) => queryClient.setQueryData(COMPANY_KEY, company),
  })
}

/** Пояс меняет «сегодня» у всех тестов: даты и ход перечитываются. */
export function useUpdateTimezone() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CompanyTimezoneIn) =>
      api<Company>('/company/timezone', { method: 'PUT', body }),
    onSuccess: (company) => {
      queryClient.setQueryData(COMPANY_KEY, company)
      void queryClient.invalidateQueries({ queryKey: ['tests'] })
    },
  })
}

export function useMembers() {
  const api = useApi()
  return useQuery({
    queryKey: MEMBERS_KEY,
    queryFn: ({ signal }) => api<Members>('/members', { signal }),
  })
}

/** Имя участника по id; приглашённый без имени виден почтой. */
export function useMemberName() {
  const members = useMembers()
  return (userId: string) => {
    const found = members.data?.members.find((member) => member.id === userId)
    return found?.name || found?.email || '…'
  }
}

export function useTeams() {
  const api = useApi()
  return useQuery({
    queryKey: TEAMS_KEY,
    queryFn: ({ signal }) => api<Teams>('/teams', { signal }),
  })
}

export function useTeam(teamId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TEAMS_KEY, teamId],
    queryFn: ({ signal }) => api<TeamDetail>(`/teams/${teamId}`, { signal }),
    enabled: teamId.length > 0,
  })
}

export function useInviteMembers() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (body: InviteIn) => api<Members>('/members/invite', { method: 'POST', body }),
    onSuccess: refresh,
  })
}

export function useUpdateMember() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ userId, ...body }: MemberUpdateIn & { userId: string }) =>
      api<void>(`/members/${userId}`, { method: 'PATCH', body }),
    onSuccess: refresh,
  })
}

export function useSetMemberStatus() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: ({ userId, disabled }: { userId: string; disabled: boolean }) =>
      api<void>(`/members/${userId}/${disabled ? 'disable' : 'enable'}`, { method: 'POST' }),
    onSuccess: refresh,
  })
}

/** «Отправить повторно» — новая ссылка, прежняя перестаёт работать (S2). */
export function useResendInvite() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (userId: string) =>
      api<void>(`/members/${userId}/invite/resend`, { method: 'POST' }),
    onSuccess: refresh,
  })
}

export function useRevokeInvite() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (userId: string) =>
      api<void>(`/members/${userId}/invite/revoke`, { method: 'POST' }),
    onSuccess: refresh,
  })
}

export function useCreateTeam() {
  const api = useApi()
  const refresh = useRefresh()
  return useMutation({
    mutationFn: (body: TeamIn) => api<Team>('/teams', { method: 'POST', body }),
    onSuccess: refresh,
  })
}

export function useUpdateTeam() {
  const api = useApi()
  const refresh = useRefresh()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ teamId, ...body }: TeamUpdateIn & { teamId: string }) =>
      api<void>(`/teams/${teamId}`, { method: 'PATCH', body }),
    onSuccess: async (_data, variables) => {
      await queryClient.invalidateQueries({ queryKey: [...TEAMS_KEY, variables.teamId] })
      await refresh()
    },
  })
}

export function useSetTeamMembers() {
  const api = useApi()
  const refresh = useRefresh()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ teamId, userIds }: { teamId: string; userIds: string[] }) =>
      api<void>(`/teams/${teamId}/members`, { method: 'PUT', body: { user_ids: userIds } }),
    onSuccess: async (_data, variables) => {
      await queryClient.invalidateQueries({ queryKey: [...TEAMS_KEY, variables.teamId] })
      await refresh()
    },
  })
}
