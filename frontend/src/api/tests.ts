import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { type Json, type Payload, request } from './client'

export type Board = Json<'/api/v1/tests', 'get'>
export type BoardColumn = Board['columns'][number]
export type Card = BoardColumn['tests'][number]
export type TestCard = Json<'/api/v1/tests/{test_id}', 'get'>
export type TestIn = Payload<'/api/v1/tests', 'post'>
export type BacklogIn = Payload<'/api/v1/tests/backlog', 'post'>
export type Platform = TestIn['platform']
export type TestStatus = Card['status']
export type ColumnName = BoardColumn['column']

export const TESTS_KEY = ['tests'] as const

/** Порядок колонок канбана — screens-spec 0.3. Бэклог — отдельный раздел, не колонка. */
export const COLUMNS: Exclude<ColumnName, 'backlog'>[] = [
  'design',
  'design_review',
  'development',
  'running',
  'analysis',
  'decision',
]

/** Платформы формы S7: порядок как в ТЗ. */
export const PLATFORMS: Platform[] = ['web', 'ios', 'android', 'backend', 'other']

export interface BoardFilter {
  teamId?: string
  mine?: boolean
  /** «Ждут меня»: следующий ход за вошедшим (N2). */
  waiting?: boolean
}

function useApi() {
  const { i18n } = useTranslation()
  return <T>(path: string, options: Parameters<typeof request>[1] = {}) =>
    request<T>(path, { locale: i18n.language, ...options })
}

function boardPath(filter: BoardFilter): string {
  const query = new URLSearchParams()
  if (filter.teamId) query.set('team_id', filter.teamId)
  if (filter.mine) query.set('mine', 'true')
  if (filter.waiting) query.set('waiting', 'true')
  const tail = query.toString()
  return tail ? `/tests?${tail}` : '/tests'
}

export function useBoard(filter: BoardFilter = {}) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, 'board', filter],
    queryFn: ({ signal }) => api<Board>(boardPath(filter), { signal }),
  })
}

export function useTest(testId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId],
    queryFn: ({ signal }) => api<TestCard>(`/tests/${testId}`, { signal }),
    enabled: testId !== null,
  })
}

export function useCreateTest() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: TestIn) => api<TestCard>('/tests', { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useCreateIdea() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: BacklogIn) =>
      api<TestCard>('/tests/backlog', { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useUpdateTest(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: TestIn) =>
      api<TestCard>(`/tests/${testId}`, { method: 'PATCH', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

/** «Дальше: уточнения ассистента» и «Вернуть в бэклог» (S7, S8). */
export function useMoveTest(action: 'design' | 'backlog') {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (testId: string) => api<TestCard>(`/tests/${testId}/${action}`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useDeleteTest() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (testId: string) => api<void>(`/tests/${testId}`, { method: 'DELETE' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export type StoryIn = Payload<'/api/v1/tests/start', 'post'>
export type RejectIn = Payload<'/api/v1/tests/{test_id}/reject', 'post'>

/** «Новый тест» с разговора: рассказ становится первой репликой чата (S7). */
export function useStartTest() {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: StoryIn) =>
      api<{ id: string }>('/tests/start', { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useRejectIdea(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: RejectIn) =>
      api<TestCard>(`/tests/${testId}/reject`, { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useRestoreIdea(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api<TestCard>(`/tests/${testId}/restore`, { method: 'POST' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export type PlanIn = Payload<'/api/v1/tests/{test_id}/plan', 'patch'>
export type Overlap = Json<'/api/v1/tests/{test_id}/overlaps', 'get'>[number]
export type Similar = Json<'/api/v1/tests/{test_id}/similar', 'get'>[number]

/** Единицы рандомизации (T5) и обязательные ответы (T3) — порядок как в ТЗ. */
export const RANDOMIZATION_UNITS = ['user', 'session', 'device', 'account', 'other'] as const
export const REQUIRED_ANSWERS = [
  'expected_effect',
  'randomization_unit',
  'guardrails',
  'exclusions',
  'variants',
] as const

export function useUpdatePlan(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: PlanIn) =>
      api<TestCard>(`/tests/${testId}/plan`, { method: 'PATCH', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function useOverlaps(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'overlaps'],
    queryFn: ({ signal }) => api<Overlap[]>(`/tests/${testId}/overlaps`, { signal }),
  })
}

export function useSimilar(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'similar'],
    queryFn: ({ signal }) => api<Similar[]>(`/tests/${testId}/similar`, { signal }),
  })
}

// --- проверка дизайна (S8b, S9) -------------------------------------------------------

export type Review = Json<'/api/v1/tests/{test_id}/review', 'get'>
export type SubmitIn = Payload<'/api/v1/tests/{test_id}/submit', 'post'>
export type PlanVersion = Json<'/api/v1/tests/{test_id}/plan/versions', 'get'>[number]
export type PlanChange = Json<'/api/v1/tests/{test_id}/plan/changes', 'get'>[number]
export type BaselineRun = Json<'/api/v1/tests/{test_id}/baseline/{run_id}', 'get'>

/** Кто проверяет, риски и прошлые решения — всё, кроме самого плана. */
export function useReview(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'review'],
    queryFn: ({ signal }) => api<Review>(`/tests/${testId}/review`, { signal }),
    // Риски зависят и от каталога, и от других людей: SQL метрики подписывают на
    // другом экране, и вернувшись, аналитик не должен упереться в прежний запрет.
    staleTime: 0,
  })
}

export function useSubmitReview(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: SubmitIn) =>
      api<TestCard>(`/tests/${testId}/submit`, { method: 'POST', body: payload }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

/** «Отозвать с проверки». Отказ тоже обновляет экран: тест, значит, уже взяли. */
export function useWithdraw(testId: string) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api<TestCard>(`/tests/${testId}/withdraw`, { method: 'POST' }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: TESTS_KEY }),
  })
}

export function usePlanVersions(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'versions'],
    queryFn: ({ signal }) => api<PlanVersion[]>(`/tests/${testId}/plan/versions`, { signal }),
  })
}

export function usePlanChanges(testId: string, pair: { number: number; against: number } | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'changes', pair],
    queryFn: ({ signal }) =>
      api<PlanChange[]>(
        `/tests/${testId}/plan/changes?number=${pair?.number}&against=${pair?.against}`,
        { signal },
      ),
    enabled: pair !== null,
  })
}

export function useBaselineRun(testId: string, runId: string | null) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'baseline', runId],
    queryFn: ({ signal }) => api<BaselineRun>(`/tests/${testId}/baseline/${runId}`, { signal }),
    enabled: runId !== null,
  })
}

export type ReviewEditIn = Payload<'/api/v1/tests/{test_id}/review/plan', 'patch'>
export type ApproveIn = Payload<'/api/v1/tests/{test_id}/review/approve', 'post'>
export type ReturnIn = Payload<'/api/v1/tests/{test_id}/review/return', 'post'>
export type BaselineIn = Payload<'/api/v1/tests/{test_id}/baseline', 'post'>
export type BaselineSaveIn = Payload<'/api/v1/tests/{test_id}/baseline/{run_id}/save', 'post'>

/**
 * Действие аналитика. Экран перечитывается и после отказа: отказ чаще всего
 * значит, что тест уже взяли или план сменился. Перечитывания не ждём: после
 * решения S9 уступает место другому экрану, и переход на доску потерялся бы.
 */
function useReviewAction<In, Out>(
  call: (api: ReturnType<typeof useApi>, input: In) => Promise<Out>,
) {
  const api = useApi()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (input: In) => call(api, input),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: TESTS_KEY })
    },
  })
}

export function useTakeReview(testId: string) {
  return useReviewAction<void, TestCard>((api) =>
    api(`/tests/${testId}/review/take`, { method: 'POST' }),
  )
}

export function useReviewEdit(testId: string) {
  return useReviewAction<ReviewEditIn, unknown>((api, body) =>
    api(`/tests/${testId}/review/plan`, { method: 'PATCH', body }),
  )
}

export function useApprove(testId: string) {
  return useReviewAction<ApproveIn, unknown>((api, body) =>
    api(`/tests/${testId}/review/approve`, { method: 'POST', body }),
  )
}

export function useReturn(testId: string) {
  return useReviewAction<ReturnIn, unknown>((api, body) =>
    api(`/tests/${testId}/review/return`, { method: 'POST', body }),
  )
}

// --- SQL базовых значений (R4) ---------------------------------------------------------

/** Запрос ещё выполняет воркер: экран спрашивает, пока он не закончит. */
const RUNNING = new Set<BaselineRun['status']>(['estimated', 'confirmed', 'running'])

/** Запросы аналитика, сверху последний: экран переживает перезагрузку. */
export function useBaselineRuns(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'baselines'],
    queryFn: ({ signal }) => api<BaselineRun[]>(`/tests/${testId}/baseline`, { signal }),
    refetchInterval: (query) => {
      const last = query.state.data?.[0]
      return last && RUNNING.has(last.status) ? 1000 : false
    },
  })
}

export function useStartBaseline(testId: string) {
  return useReviewAction<BaselineIn, BaselineRun>((api, body) =>
    api(`/tests/${testId}/baseline`, { method: 'POST', body }),
  )
}

export function useBaselineDecision(testId: string, decision: 'confirm' | 'refuse') {
  return useReviewAction<string, BaselineRun>((api, runId) =>
    api(`/tests/${testId}/baseline/${runId}/${decision}`, { method: 'POST' }),
  )
}

export function useApplyBaseline(testId: string) {
  return useReviewAction<{ runId: string; versionId: string }, unknown>(
    (api, { runId, versionId }) =>
      api(`/tests/${testId}/baseline/${runId}/apply`, {
        method: 'POST',
        body: { version_id: versionId },
      }),
  )
}

export function useSaveBaseline(testId: string) {
  return useReviewAction<BaselineSaveIn & { runId: string }, unknown>((api, { runId, ...body }) =>
    api(`/tests/${testId}/baseline/${runId}/save`, { method: 'POST', body }),
  )
}

// --- проверка назначений (этап 7) ------------------------------------------------------

export type AssignmentCheck = Json<'/api/v1/tests/{test_id}/assignment-checks/{run_id}', 'get'>

const CHECKING = new Set<AssignmentCheck['status']>(['estimated', 'confirmed', 'running'])

/** Проверки назначений, сверху последняя; опрос — пока её выполняет воркер. */
export function useAssignmentChecks(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'assignment-checks'],
    queryFn: ({ signal }) =>
      api<AssignmentCheck[]>(`/tests/${testId}/assignment-checks`, { signal }),
    refetchInterval: (query) => {
      const last = query.state.data?.[0]
      return last && CHECKING.has(last.status) ? 1000 : false
    },
  })
}

export function useStartAssignmentCheck(testId: string) {
  return useReviewAction<void, AssignmentCheck>((api) =>
    api(`/tests/${testId}/assignment-checks`, { method: 'POST' }),
  )
}

export function useAssignmentCheckDecision(testId: string, decision: 'confirm' | 'refuse') {
  return useReviewAction<string, AssignmentCheck>((api, runId) =>
    api(`/tests/${testId}/assignment-checks/${runId}/${decision}`, { method: 'POST' }),
  )
}

// --- задача на разработку и запуск (S16, S10) -------------------------------------------

export type DevTask = Json<'/api/v1/tests/{test_id}/dev-task', 'get'>
export type DevTaskIn = Payload<'/api/v1/tests/{test_id}/dev-task', 'put'>
export type Run = Json<'/api/v1/tests/{test_id}/run', 'get'>
export type LaunchIn = Payload<'/api/v1/tests/{test_id}/launch', 'post'>

/** Задачу правят и люди, и ассистент: вернувшись на экран, перечитываем. */
export function useDevTask(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'dev-task'],
    queryFn: ({ signal }) => api<DevTask>(`/tests/${testId}/dev-task`, { signal }),
    staleTime: 0,
  })
}

export function useSaveDevTask(testId: string) {
  return useReviewAction<DevTaskIn, DevTask>((api, body) =>
    api(`/tests/${testId}/dev-task`, { method: 'PUT', body }),
  )
}

/** Даты, просьбы об изменении и права — всё считает сервер по поясу компании. */
export function useRun(testId: string) {
  const api = useApi()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'run'],
    queryFn: ({ signal }) => api<Run>(`/tests/${testId}/run`, { signal }),
    staleTime: 0,
  })
}

export function useLaunch(testId: string) {
  return useReviewAction<LaunchIn, TestCard>((api, body) =>
    api(`/tests/${testId}/launch`, { method: 'POST', body }),
  )
}

// --- изменение плана и остановка (S10b) -------------------------------------------------

export type RunChange = Run['changes'][number]
export type PlannedStartIn = Payload<'/api/v1/tests/{test_id}/launch/planned-start', 'put'>
export type ChangePreviewIn = Payload<'/api/v1/tests/{test_id}/plan-changes/preview', 'post'>
export type ChangePreview = Json<'/api/v1/tests/{test_id}/plan-changes/preview', 'post'>
export type ChangeRequestIn = Payload<'/api/v1/tests/{test_id}/plan-changes', 'post'>
export type StopIn = Payload<'/api/v1/tests/{test_id}/stop', 'post'>
export type StopReason = StopIn['reason']

/** Порядок причин в окне: самая частая и срочная — первой. */
export const STOP_REASONS: StopReason[] = ['harm', 'not_needed', 'already_visible']

export function useMoveStart(testId: string) {
  return useReviewAction<PlannedStartIn, TestCard>((api, body) =>
    api(`/tests/${testId}/launch/planned-start`, { method: 'PUT', body }),
  )
}

/** Пересчёт мощности до отправки: ничего не сохраняет, поэтому кеш не трогаем. */
export function usePreviewChange(testId: string) {
  const api = useApi()
  return useMutation({
    mutationFn: (body: ChangePreviewIn) =>
      api<ChangePreview>(`/tests/${testId}/plan-changes/preview`, { method: 'POST', body }),
  })
}

export function useRequestChange(testId: string) {
  return useReviewAction<ChangeRequestIn, TestCard>((api, body) =>
    api(`/tests/${testId}/plan-changes`, { method: 'POST', body }),
  )
}

/** Решение по просьбе: одобрить, отказать (с комментарием) или отозвать свою. */
export function useChangeDecision(testId: string, decision: 'approve' | 'return' | 'withdraw') {
  return useReviewAction<{ changeId: string; comment?: string }, TestCard>(
    (api, { changeId, comment }) =>
      api(`/tests/${testId}/plan-changes/${changeId}/${decision}`, {
        method: 'POST',
        body: decision === 'withdraw' ? undefined : { comment: comment ?? '' },
      }),
  )
}

export function useStopEarly(testId: string) {
  return useReviewAction<StopIn, TestCard>((api, body) =>
    api(`/tests/${testId}/stop`, { method: 'POST', body }),
  )
}
