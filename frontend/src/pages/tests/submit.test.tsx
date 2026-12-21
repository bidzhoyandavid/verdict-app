import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ANALYST_ID,
  apiError,
  DESIGN_ROUTES,
  type Handler,
  METRIC,
  PLAN_VERSION,
  REVIEW,
  stubApi,
  stubEventSource,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

const PATH = `/tests/${TEST_ID}`
const READY = { ...TEST_IN_DESIGN, missing_answers: [] }
const RETURNED = {
  id: '12121212-1212-7212-8212-121212121212',
  kind: 'design',
  decision: 'returned',
  reviewer_id: ANALYST_ID,
  plan_version_id: PLAN_VERSION.id,
  comment: 'Эффект завышен',
  field_refs: ['expected_effect', 'hypothesis'],
  created_at: '2026-12-18T12:00:00Z',
}

function open(test: object, review: object = {}, more: Record<string, Handler> = {}) {
  const events = stubEventSource()
  const calls = stubApi({
    ...DESIGN_ROUTES,
    [`GET /api/v1/tests/${TEST_ID}`]: { status: 200, body: test },
    [`GET /api/v1/tests/${TEST_ID}/review`]: { status: 200, body: { ...REVIEW, ...review } },
    ...more,
  })
  return { calls, events, user: userEvent.setup(), ...renderApp({ path: PATH }) }
}

describe('[stage5] отправка аналитику (S8b)', () => {
  it('отправляет выбранному аналитику с комментарием и уводит на доску', async () => {
    const { calls, user, router } = open(
      READY,
      {},
      { [`POST /api/v1/tests/${TEST_ID}/submit`]: { status: 200, body: READY } },
    )

    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText('План готов к проверке.')).toBeInTheDocument()
    await user.selectOptions(
      dialog.getByLabelText('Кому'),
      await dialog.findByRole('option', { name: 'Борис — проверок сейчас: 2' }),
    )
    await user.type(dialog.getByLabelText('Комментарий аналитику'), 'Посмотрите эффект')
    await user.click(dialog.getByRole('button', { name: 'Отправить на проверку' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      reviewer_id: ANALYST_ID,
      comment: 'Посмотрите эффект',
    })
  })

  it('без выбора тест уходит в пул', async () => {
    const { calls, user } = open(
      READY,
      {},
      { [`POST /api/v1/tests/${TEST_ID}/submit`]: { status: 200, body: READY } },
    )
    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))
    await user.click(screen.getByRole('button', { name: 'Отправить на проверку' }))
    await waitFor(() =>
      expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
        reviewer_id: null,
        comment: '',
      }),
    )
  })

  it('неготовый план не отправить: окно говорит, чего не хватает', async () => {
    const { user } = open(
      { ...TEST_IN_DESIGN, plan: { ...PLAN_VERSION, estimate: {} } },
      { reviewers: [] },
    )
    await user.type(await screen.findByLabelText('Критерий решения'), 'Рост')
    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))

    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/несохранённые правки/)).toBeInTheDocument()
    expect(dialog.getByText(/Ограничители, Исключения/)).toBeInTheDocument()
    expect(dialog.getByText(/Предрасчёта нет/)).toBeInTheDocument()
    expect(dialog.getByText(/некому проверить/)).toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Отправить на проверку' })).toBeDisabled()
  })

  it('показывает риски плана словами', async () => {
    const { user } = open(READY, {
      attention: [
        { code: 'metric_sql_unverified', level: 'blocker', details: {} },
        {
          code: 'unit_mismatch',
          level: 'warning',
          details: { unit: 'session', metric_unit: 'order' },
        },
        {
          code: 'small_sample',
          level: 'warning',
          details: { sample_per_group: 400, threshold: 1000 },
        },
        { code: 'overlap', level: 'warning', details: { tests: [{ name: 'Новый онбординг' }] } },
        {
          code: 'assignments_missing',
          level: 'warning',
          details: { fields: ['assignment_table', 'control_variant'] },
        },
        {
          code: 'assignments_problem',
          level: 'warning',
          details: { findings: ['control_missing', 'units_in_several_variants'] },
        },
      ],
    })
    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))

    const list = within(screen.getByRole('region', { name: 'На что обратить внимание' }))
    expect(list.getByText(/Мешает одобрить: у главной метрики нет/)).toBeInTheDocument()
    expect(list.getByText(/\(Сессия\) не совпадает с единицей метрики \(Заказ\)/)).toBeVisible()
    expect(list.getByText(/400 на группу при пороге 1000/)).toBeInTheDocument()
    expect(list.getByText(/Новый онбординг/)).toBeInTheDocument()
    expect(
      list.getByText(/не указаны назначения: Таблица назначений, Контрольная группа/),
    ).toBeInTheDocument()
    expect(
      list.getByText(/контрольной группы нет среди вариантов; есть единицы в нескольких/),
    ).toBeInTheDocument()
  })

  it('возвращённый тест идёт тому же аналитику, выбора нет', async () => {
    const { user } = open(
      { ...READY, status: 'design_returned' },
      { fixed_reviewer_id: ANALYST_ID, approvals: [RETURNED] },
    )
    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(await dialog.findByText(/тому же аналитику: Борис/)).toBeInTheDocument()
    expect(dialog.queryByLabelText('Кому')).not.toBeInTheDocument()
  })

  it('отказ сервера виден в окне', async () => {
    const { user } = open(
      READY,
      {},
      {
        [`POST /api/v1/tests/${TEST_ID}/submit`]: apiError(
          409,
          'test_busy',
          'План теста сейчас меняется.',
        ),
      },
    )
    await user.click(await screen.findByRole('button', { name: 'Отправить аналитику' }))
    await user.click(screen.getByRole('button', { name: 'Отправить на проверку' }))
    expect(await screen.findByText('План теста сейчас меняется.')).toBeInTheDocument()
  })
})

describe('[stage5] автор, пока тест у аналитика', () => {
  const SENT = { ...READY, status: 'design_review', can_edit: false }

  it('отзывает тест, пока его никто не взял', async () => {
    const { calls, user } = open(
      SENT,
      {},
      { [`POST /api/v1/tests/${TEST_ID}/withdraw`]: { status: 200, body: READY } },
    )
    expect(await screen.findByText(/ждёт, кто из аналитиков/)).toBeInTheDocument()
    // Своему тесту экран не говорит «его ведёт автор».
    expect(screen.queryByText(/можете только смотреть/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Отозвать с проверки' }))
    await waitFor(() => expect(calls.some((call) => call.path.endsWith('/withdraw'))).toBe(true))
  })

  it('взятый тест не отозвать, видно, кто проверяет', async () => {
    open(SENT, { reviewer_id: ANALYST_ID, taken_at: '2026-12-18T12:00:00Z' })
    expect(await screen.findByText('Дизайн проверяет Борис.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Отозвать с проверки' })).not.toBeInTheDocument()
  })

  it('показывает, что изменил аналитик', async () => {
    const edited = { ...PLAN_VERSION, id: 'v3', number: 3, created_by: ANALYST_ID }
    open(
      SENT,
      { reviewer_id: ANALYST_ID, taken_at: '2026-12-18T12:00:00Z' },
      {
        [`GET /api/v1/tests/${TEST_ID}/plan/versions`]: {
          status: 200,
          body: [edited, PLAN_VERSION],
        },
        [`GET /api/v1/tests/${TEST_ID}/plan/changes?number=3&against=2`]: {
          status: 200,
          body: [
            { group: 'plan', field: 'expected_effect', before: 0.1, after: 0.05 },
            { group: 'estimate', field: 'sample_total', before: 22000, after: 88000 },
            { group: 'estimate', field: 'comparisons', before: 1, after: 2 },
            { group: 'baseline_sql', field: 'baseline_run_id', before: null, after: 'x' },
          ],
        },
      },
    )
    const table = within(await screen.findByRole('region', { name: 'Что изменил аналитик' }))
    expect(table.getByRole('row', { name: 'Ожидаемый эффект 0.1 0.05' })).toBeInTheDocument()
    expect(table.getByRole('row', { name: 'Выборка всего 22000 88000' })).toBeInTheDocument()
    expect(table.getByRole('row', { name: 'Запрос базовых значений изменено' })).toBeVisible()
    expect(table.queryByText('comparisons')).not.toBeInTheDocument()
  })
})

describe('[stage5] возврат на S8', () => {
  it('показывает комментарий и подсвечивает названные поля', async () => {
    open({ ...READY, status: 'design_returned' }, { approvals: [RETURNED] })

    expect(await screen.findByText('Борис просит доработать дизайн')).toBeInTheDocument()
    expect(screen.getByText('Эффект завышен')).toBeInTheDocument()
    expect(screen.getByText('Что исправить: Ожидаемый эффект, Гипотеза.')).toBeInTheDocument()
    expect(screen.getByLabelText('Ожидаемый эффект')).toHaveAccessibleDescription(
      'Аналитик просит исправить это поле',
    )
    expect(screen.getByLabelText('Базовое значение')).not.toHaveAccessibleDescription()
  })
})

describe('[stage5] план на S8', () => {
  it('ассистент поменял план — поле обновилось, а правка человека цела', async () => {
    let value = 0.12
    const { events, user, calls } = open(
      READY,
      {},
      {
        [`GET /api/v1/tests/${TEST_ID}`]: () => ({
          status: 200,
          body: {
            ...READY,
            plan: { ...PLAN_VERSION, plan: { ...PLAN_VERSION.plan, baseline_value: value } },
          },
        }),
        [`PATCH /api/v1/tests/${TEST_ID}/plan`]: { status: 200, body: READY },
      },
    )
    await user.type(await screen.findByLabelText('Критерий решения'), 'Рост')
    await waitFor(() => expect(events.last).not.toBeNull())

    value = 0.2
    events.last?.emit({
      id: '66666666-6666-7666-8666-666666666666',
      role: 'tool',
      text: '{}',
      context: { name: 'update_plan_field' },
      author_id: null,
      created_at: '2026-12-18T10:01:00Z',
    })

    await waitFor(() => expect(screen.getByLabelText('Базовое значение')).toHaveValue(0.2))
    expect(screen.getByLabelText('Критерий решения')).toHaveValue('Рост')
    // Сохранение не возвращает в план прежнее базовое значение.
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))
    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
        fields: { decision_rule: 'Рост' },
        answers: {},
        recompute: true,
      }),
    )
  })

  function withMetric(type: string) {
    return open(
      READY,
      {},
      {
        'GET /api/v1/catalog/metrics?include_archived=false': {
          status: 200,
          body: { metrics: [{ ...METRIC, metric_type: type }] },
        },
        [`PATCH /api/v1/tests/${TEST_ID}/plan`]: { status: 200, body: READY },
      },
    )
  }

  it('для среднего спрашивает разброс и отправляет его в план', async () => {
    const { user, calls } = withMetric('mean')
    await user.type(await screen.findByLabelText(/Разброс/), '15')
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))
    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toMatchObject({
        fields: { baseline_std: 15 },
      }),
    )
  })

  it('для доли разброс не спрашивает', async () => {
    const { calls } = withMetric('proportion')
    await screen.findByLabelText('Базовое значение')
    await waitFor(() =>
      expect(calls.some((call) => call.path.includes('/catalog/metrics'))).toBe(true),
    )
    expect(screen.queryByLabelText(/Разброс/)).not.toBeInTheDocument()
  })

  it('«Показать запрос» открывает SQL базового значения', async () => {
    const { user } = open(
      { ...READY, plan: { ...PLAN_VERSION, baseline_run_id: 'run' } },
      {},
      {
        [`GET /api/v1/tests/${TEST_ID}/baseline/run`]: {
          status: 200,
          body: {
            sql: 'SELECT user_id AS unit_id, max(paid) AS value FROM shop.orders GROUP BY user_id',
            estimate_rows: 5000,
          },
        },
      },
    )
    await user.click(await screen.findByRole('button', { name: 'Показать запрос' }))
    expect(await screen.findByText(/SELECT user_id AS unit_id/)).toBeInTheDocument()
    expect(screen.getByText(/5000/)).toBeInTheDocument()
  })
})
