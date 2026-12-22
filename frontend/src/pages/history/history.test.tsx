import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { METRIC, stubApi, TEAM, TEST_ID, TESTS_ROUTES } from '@/test/api'
import { renderApp } from '@/test/render'

const ROW = {
  test_id: TEST_ID,
  name: 'Кнопка «Купить» выше',
  team_id: TEAM.id,
  primary_metric_id: METRIC.id,
  decision: 'no_ship',
  reason: 'Кнопка ломает вёрстку',
  decided_at: '2026-12-10T10:00:00Z',
  verdict: 'no_effect',
  effect: {
    variant: 'treatment',
    absolute_diff: 0.001,
    relative_lift: 0.012,
    ci_low: -0.01,
    ci_high: 0.012,
    significant: false,
  },
}

const ROUTES = {
  ...TESTS_ROUTES,
  'GET /api/v1/catalog/metrics?include_archived=true': {
    status: 200,
    body: { metrics: [METRIC] },
  },
  'GET /api/v1/history': { status: 200, body: { rows: [ROW], summary: null } },
}

describe('[stage9] история тестов (S16-h)', () => {
  it('строка — тест, команда, метрика, эффект и решение; клик ведёт в карточку', async () => {
    stubApi(ROUTES)
    renderApp({ path: '/history' })

    const table = await screen.findByRole('table', { name: 'Завершённые тесты' })
    const row = within(table).getByRole('row', { name: /Кнопка «Купить» выше/ })
    expect(within(row).getByText('Growth')).toBeInTheDocument()
    expect(within(row).getByText('Конверсия в заказ')).toBeInTheDocument()
    expect(within(row).getByText('+1.2 %')).toBeInTheDocument()
    expect(within(row).getByText('без значимой разницы')).toBeInTheDocument()
    expect(within(row).getByText('Не выкатывать')).toBeInTheDocument()
    expect(within(row).getByText('Кнопка ломает вёрстку')).toBeInTheDocument()
    expect(within(row).getByRole('link', { name: ROW.name })).toHaveAttribute(
      'href',
      `/tests/${TEST_ID}`,
    )
  })

  it('фильтры уходят на сервер; по метрике — сводка', async () => {
    const calls = stubApi({
      ...ROUTES,
      [`GET /api/v1/history?metric_id=${METRIC.id}`]: {
        status: 200,
        body: {
          rows: [ROW],
          summary: { metric_id: METRIC.id, tests: 3, shipped: 2, typical_lift: 0.05 },
        },
      },
      [`GET /api/v1/history?metric_id=${METRIC.id}&decision=ship`]: {
        status: 200,
        body: {
          rows: [],
          summary: { metric_id: METRIC.id, tests: 0, shipped: 0, typical_lift: null },
        },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/history' })
    await screen.findByRole('table', { name: 'Завершённые тесты' })

    await user.selectOptions(screen.getByLabelText('Метрика'), METRIC.id)
    expect(
      await screen.findByText('Тестов: 3 · выкатили: 2 · типичный эффект выкаченных: +5 %'),
    ).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Решение'), 'ship')
    expect(await screen.findByText('Завершённых тестов не нашлось.')).toBeInTheDocument()
    await waitFor(() =>
      expect(calls.some((call) => call.path.endsWith('decision=ship'))).toBe(true),
    )
  })
})
