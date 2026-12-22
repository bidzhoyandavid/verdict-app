import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'

import { request } from './client'
import type { components } from './schema'
import { TESTS_KEY } from './tests'

export type Report = components['schemas']['ReportOut']
export type ReportMetric = Report['metrics'][number]
export type ReportQuery = Report['queries'][number]
export type DataDeviation = Report['data_deviations'][number]

/** Plotly-фигура с бэкенда: экран её только рисует. */
export interface Figure {
  data: unknown[]
  layout: Record<string, unknown>
}

/** Сравнение варианта с контролем — как его пишет конвейер (`domain/effects.py`). */
export interface Comparison {
  variant: string
  n_control: number
  n_treatment: number
  control_mean: number | null
  treatment_mean: number | null
  absolute_diff: number | null
  relative_lift: number | null
  ci_low: number | null
  ci_high: number | null
  ci_level: number
  p_value: number | null
  p_adjusted: number | null
  significant: boolean
  outcome: 'better' | 'worse' | 'flat'
}

export interface Check {
  code: 'srm' | 'overlap' | 'nulls' | 'outliers' | 'sample' | 'balance'
  status: 'ok' | 'warning' | 'unavailable'
  metric_id?: string
  facts: Record<string, unknown>
}

export interface SegmentReport {
  segment: string
  variant: string
  heterogeneity_p?: number | null
  skipped_reason?: string
  scale?: 'metric' | 'linearized'
  effects: {
    value: string
    n_control: number
    n_treatment: number
    absolute_diff: number | null
    ci_low: number | null
    ci_high: number | null
    p_adjusted: number | null
    significant: boolean
  }[]
}

export interface VerdictResult {
  code: 'ship' | 'tradeoff' | 'rollback' | 'no_effect' | 'inconclusive'
  variant: string | null
  powered: boolean
  caveats: string[]
  guardrails_worse: Record<string, string[]>
}

/** Отчёт по последнему готовому прогону (S12). Без готового — 404, это не ошибка. */
export function useReport(testId: string) {
  const { i18n } = useTranslation()
  return useQuery({
    queryKey: [...TESTS_KEY, testId, 'report', i18n.language],
    queryFn: ({ signal }) =>
      request<Report>(`/tests/${testId}/report`, { locale: i18n.language, signal }),
    retry: false,
  })
}
