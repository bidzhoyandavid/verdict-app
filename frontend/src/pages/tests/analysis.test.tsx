import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ANALYST_ID,
  DESIGN_ROUTES,
  type Handler,
  METRIC,
  ME,
  stubApi,
  stubEventSource,
  TEST_DETAIL,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

const API = `/api/v1/tests/${TEST_ID}`
const PATH = `/tests/${TEST_ID}`
const RUN_ID = 'aaaaaaaa-1111-7aaa-8aaa-aaaaaaaaaaaa'
const SQL = 'SELECT user_id AS unit_id,\n  max(paid) AS value\nFROM shop.orders\nGROUP BY user_id'

/** S10 остановленного теста: сроки и причина — из прошлого этапа. */
const STOPPED = {
  timezone: 'Europe/Moscow',
  today: '2026-12-20',
  planned_start: '2026-12-01',
  started_on: '2026-12-01',
  planned_stop: '2026-12-15',
  duration_days: 14,
  stopped_at: null,
  stop_reason: null,
  stop_details: '',
  decision_overdue: false,
  can_manage: false,
  can_decide: false,
  can_withdraw: false,
  changes: [],
}

function cardIn(status: string) {
  return {
    ...TEST_IN_DESIGN,
    status,
    can_edit: false,
    missing_answers: [],
    plan: {
      ...TEST_IN_DESIGN.plan,
      frozen_at: '2026-12-01T10:00:00Z',
      analysis: {
        alpha: 0.05,
        variants: 2,
        comparisons_per_metric: 1,
        corrections: {},
        metrics: [
          { metric_id: METRIC.id, role: 'primary', metric_type: 'proportion', method: 'z_test' },
        ],
      },
    },
  }
}

function run(more: object = {}) {
  return {
    id: RUN_ID,
    status: 'draft',
    source: 'warehouse',
    dataset_id: null,
    plan_version_id: TEST_IN_DESIGN.plan.id,
    metrics: [
      {
        metric_id: METRIC.id,
        role: 'primary',
        metric_type: 'proportion',
        metric_version_id: null,
        skipped: null,
        sql_edited: false,
        query: {
          id: 'q1',
          status: 'estimated',
          sql: SQL,
          estimate_rows: 2000,
          estimate_bytes: null,
          estimate_cost: null,
          over_limit: false,
          error_code: '',
          error_message: '',
        },
      },
    ],
    deviations: [],
    confirmed_by: null,
    confirmed_at: null,
    steps: [],
    questions: [],
    results: {},
    error_code: '',
    error_message: '',
    created_by: ME.id,
    created_at: '2026-12-20T10:00:00Z',
    started_at: null,
    finished_at: null,
    can_confirm: false,
    ...more,
  }
}

function routes(status: string, runs: object[], more: Record<string, Handler> = {}) {
  return {
    ...DESIGN_ROUTES,
    [`GET ${API}`]: { status: 200, body: cardIn(status) },
    [`GET ${API}/analysis`]: { status: 200, body: runs },
    'GET /api/v1/catalog/metrics?include_archived=true': {
      status: 200,
      body: { metrics: [METRIC] },
    },
    ...more,
  }
}

function sent(calls: ReturnType<typeof stubApi>, method: string, path: string) {
  return calls.filter((call) => call.method === method && call.path === `${API}${path}`)
}

describe('[stage7] анализ (S11a, S11)', () => {
  it('срок вышел: анализ начинают на S10, из хранилища строго по плану', async () => {
    stubEventSource()
    const calls = stubApi(
      routes('analysis_due', [], {
        'GET /api/v1/auth/me': {
          status: 200,
          body: { ...ME, permissions: [...ME.permissions, 'tests.view', 'analysis.run'] },
        },
        [`GET ${API}/run`]: { status: 200, body: STOPPED },
        [`GET ${API}/dev-task`]: { status: 200, body: { revision: 0 } },
        [`POST ${API}/analysis`]: { status: 201, body: run() },
      }),
    )
    renderApp({ path: PATH })

    await screen.findByRole('heading', { level: 1, name: TEST_DETAIL.name })
    expect(screen.getByLabelText('Хранилище')).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Начать анализ' }))

    await waitFor(() => expect(sent(calls, 'POST', '/analysis')).toHaveLength(1))
    expect(sent(calls, 'POST', '/analysis')[0]?.body).toEqual({ source: 'warehouse' })
  })

  it('отклонение показывает слова человека и цену в мощности, его можно убрать', async () => {
    stubEventSource()
    const window = {
      type: 'window',
      drop_first_days: 3,
      drop_last_days: 0,
      instruction: 'без первых трёх дней',
      impact: {
        kind: 'window',
        days_before: 14,
        days_after: 11,
        mde_relative_before: 0.1,
        mde_relative_after: 0.113,
      },
    }
    const calls = stubApi(
      routes('analysis', [run({ deviations: [window] })], {
        [`PUT ${API}/analysis/${RUN_ID}/deviations`]: { status: 200, body: run() },
      }),
    )
    renderApp({ path: PATH })

    const list = await screen.findByRole('region', { name: 'Отклонения от плана' })
    expect(within(list).getByText('Окно: без первых 3 и последних 0 дней')).toBeInTheDocument()
    expect(within(list).getByText('«без первых трёх дней»')).toBeInTheDocument()
    expect(
      within(list).getByText('Дней: 14 → 11. Минимальный заметный эффект: 10 % → 11.3 %.'),
    ).toBeInTheDocument()
    // С отклонением прогон не запускают, а отправляют подписавшему.
    expect(screen.getByRole('button', { name: 'Отправить на подтверждение' })).toBeEnabled()

    await userEvent.click(within(list).getByRole('button', { name: 'Убрать' }))
    await waitFor(() =>
      expect(sent(calls, 'PUT', `/analysis/${RUN_ID}/deviations`)).toHaveLength(1),
    )
    expect(sent(calls, 'PUT', `/analysis/${RUN_ID}/deviations`)[0]?.body).toEqual({
      deviations: [],
    })
  })

  it('правка SQL подсвечивает строки, которых не было в плане', async () => {
    stubEventSource()
    const edit = {
      type: 'sql_edit',
      metric_id: METRIC.id,
      sql: SQL.replace('max(paid)', 'max(delivered)'),
      sql_before: SQL,
      impact: { kind: 'metric_redefined' },
    }
    stubApi(routes('analysis', [run({ deviations: [edit] })]))
    renderApp({ path: PATH })

    const diff = await screen.findByLabelText('Изменённый SQL')
    const changed = within(diff).getByText('max(delivered) AS value')
    expect(changed.className).toContain('bg-amber')
    expect(within(diff).getByText('FROM shop.orders').className).not.toContain('bg-amber')
    expect(
      screen.getByText('Метрика переопределена: это уже не то, что одобряли.'),
    ).toBeInTheDocument()
  })

  it('подтверждает только подписавший план; остальные видят, кого ждут', async () => {
    stubEventSource()
    const waiting = run({
      status: 'awaiting_confirmation',
      deviations: [{ type: 'outliers', upper_q: 0.99, impact: { kind: 'same_sample' } }],
    })
    const calls = stubApi(
      routes('analysis', [{ ...waiting, can_confirm: true }], {
        [`POST ${API}/analysis/${RUN_ID}/confirm`]: {
          status: 200,
          body: { ...waiting, status: 'queued', confirmed_by: ANALYST_ID },
        },
      }),
    )
    renderApp({ path: PATH })

    expect(
      await screen.findByText('Вы подписали план: проверьте отклонения и подтвердите запуск.'),
    ).toBeInTheDocument()
    // Подтверждённое отклонение уже не правят.
    expect(screen.queryByRole('button', { name: 'Убрать' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить и запустить' }))
    await waitFor(() => expect(sent(calls, 'POST', `/analysis/${RUN_ID}/confirm`)).toHaveLength(1))
  })

  it('не подписавший план подтвердить не может', async () => {
    stubEventSource()
    stubApi(
      routes('analysis', [
        run({ status: 'awaiting_confirmation', deviations: [{ type: 'outliers' }] }),
      ]),
    )
    renderApp({ path: PATH })

    expect(
      await screen.findByText('Отклонения ждут аналитика, подписавшего план. Ему ушло письмо.'),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Подтвердить и запустить' }),
    ).not.toBeInTheDocument()
  })

  it('данные разошлись с планом: вопрос ждёт ответа человека', async () => {
    stubEventSource()
    const asking = run({
      status: 'waiting_answer',
      steps: [
        { name: 'data', status: 'done', details: {} },
        { name: 'checks', status: 'done', details: {} },
      ],
      questions: [
        {
          id: 'undersampled',
          code: 'undersampled',
          facts: { reached: 0.4 },
          options: ['continue', 'stop'],
          answer: null,
        },
      ],
    })
    const calls = stubApi(
      routes('analysis', [asking], {
        [`POST ${API}/analysis/${RUN_ID}/answers`]: { status: 200, body: asking },
      }),
    )
    renderApp({ path: PATH })

    const steps = await screen.findByRole('list', { name: 'Ход анализа' })
    expect(within(steps).getAllByText('готово')).toHaveLength(2)
    const question = screen.getByRole('group', { name: 'Выборка меньше плановой' })
    // Факты — словами и процентами, а не ключами и долями.
    expect(within(question).getByText('Набрано от плана: 40 %')).toBeInTheDocument()
    const answer = screen.getByRole('button', { name: 'Ответить' })
    expect(answer).toBeDisabled()

    await userEvent.click(within(question).getByLabelText('Продолжить с оговоркой'))
    await userEvent.click(answer)
    await waitFor(() => expect(sent(calls, 'POST', `/analysis/${RUN_ID}/answers`)).toHaveLength(1))
    expect(sent(calls, 'POST', `/analysis/${RUN_ID}/answers`)[0]?.body).toEqual({
      answers: { undersampled: 'continue' },
    })
  })

  it('готовый анализ ведёт на отчёт (S12), а не на ход прогона', async () => {
    stubEventSource()
    stubApi(
      routes('conclusion_review', [run({ status: 'done' })], {
        [`GET ${API}/report`]: { status: 404, body: { code: 'not_found', message: '' } },
      }),
    )
    renderApp({ path: PATH })

    expect(await screen.findByRole('button', { name: 'Для команды' })).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Ход анализа' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Начать анализ' })).not.toBeInTheDocument()
  })
})

describe('[stage8] агент предупреждает о расхождениях данных', () => {
  it('пока анализ ждёт ответа, в чате — предупреждение агента, а не событие кода', async () => {
    stubEventSource()
    const asking = run({
      status: 'waiting_answer',
      questions: [
        {
          id: 'nulls_high',
          code: 'nulls_high',
          facts: { share: 0.98 },
          options: ['continue', 'stop'],
          answer: null,
        },
      ],
    })
    const event = {
      id: 'e1',
      role: 'event',
      text: '[Verdict event] The analysis run stopped with questions about the data.',
      context: { event: 'analysis_questions' },
      author_id: null,
      created_at: '2026-12-20T10:00:00Z',
    }
    const warning = {
      ...event,
      id: 'e2',
      role: 'assistant',
      text: 'У 98 % пользователей нет значения метрики — проверьте unit_id в SQL метрики.',
      context: {},
    }
    stubApi(
      routes('analysis', [asking], {
        [`GET ${API}/messages`]: {
          status: 200,
          body: { messages: [event, warning], pending_question: null, tokens_used: 300 },
        },
      }),
    )
    renderApp({ path: PATH })

    expect(await screen.findByText(warning.text)).toBeInTheDocument()
    expect(screen.queryByText(event.text)).not.toBeInTheDocument()
    // Решение — за человеком: вопрос на экране остаётся открытым.
    expect(screen.getByRole('group', { name: 'Много пустых значений метрики' })).toBeVisible()
  })
})

describe('[stage8] вывод возвращён с вопросом', () => {
  it('на S11a виден вопрос аналитика и что делать дальше', async () => {
    stubEventSource()
    stubApi(
      routes('conclusion_returned', [run({ status: 'done' })], {
        [`GET ${API}/report`]: {
          status: 200,
          body: {
            review: {
              reviewers: [],
              can_decide: false,
              needs_early_confirmation: false,
              history: [
                {
                  decision: 'returned',
                  comment: 'Проверьте iOS отдельно',
                  reviewer: { id: ME.id, name: 'Борис' },
                  run_id: null,
                  created_at: '2026-12-21T12:00:00Z',
                },
              ],
            },
          },
        },
      }),
    )
    renderApp({ path: PATH })

    expect(await screen.findByText('Вывод возвращён с вопросом — Борис')).toBeInTheDocument()
    expect(screen.getByText('Проверьте iOS отдельно')).toBeInTheDocument()
    expect(screen.getByText(/запустите анализ заново/)).toBeInTheDocument()
  })
})
