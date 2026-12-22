import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { request } from './client'
import type { components } from './schema'
import { TESTS_KEY } from './tests'

export type History = components['schemas']['HistoryOut']
export type HistoryRow = History['rows'][number]
export type HistoryFilter = {
  q?: string
  metricId?: string
  teamId?: string
  decision?: 'ship' | 'no_ship'
  dateFrom?: string
  dateTo?: string
}

const HISTORY_KEY = ['history'] as const

/** S16-h: пустые фильтры в запрос не идут — сервер понимает их как «все». */
export function useHistory(filter: HistoryFilter) {
  const { i18n } = useTranslation()
  const params = new URLSearchParams()
  const pairs: [string, string | undefined][] = [
    ['q', filter.q?.trim()],
    ['metric_id', filter.metricId],
    ['team_id', filter.teamId],
    ['decision', filter.decision],
    ['date_from', filter.dateFrom],
    ['date_to', filter.dateTo],
  ]
  for (const [name, value] of pairs) if (value) params.set(name, value)
  const query = params.toString()
  return useQuery({
    queryKey: [...HISTORY_KEY, query],
    queryFn: ({ signal }) =>
      request<History>(`/history${query ? `?${query}` : ''}`, { locale: i18n.language, signal }),
    // Пока печатают в поиске, таблица не мигает пустотой между ответами.
    placeholderData: keepPreviousData,
  })
}

export type TimelineEvent = components['schemas']['TimelineEventOut']

/** H1: полная история теста одной лентой — для карточки завершённого теста (S17). */
export function useTimeline(testId: string) {
  const { i18n } = useTranslation()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'timeline'],
    queryFn: ({ signal }) =>
      request<TimelineEvent[]>(`/tests/${testId}/timeline`, { locale: i18n.language, signal }),
  })
}
