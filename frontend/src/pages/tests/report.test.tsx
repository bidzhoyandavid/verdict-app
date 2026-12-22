import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import {
  ANALYST_ID,
  DESIGN_ROUTES,
  type Handler,
  METRIC,
  ME,
  PLAN_VERSION,
  REVIEW,
  stubApi,
  stubEventSource,
  TEST_DETAIL,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

// Plotly в jsdom не рисует: проверяем, что фигура дошла и подписана.
vi.mock('plotly.js-dist-min', () => ({
  default: { react: vi.fn<() => Promise<void>>(async () => {}), purge: vi.fn<() => void>() },
}))

const API = `/api/v1/tests/${TEST_ID}`
const PATH = `/tests/${TEST_ID}`
const RUN_ID = 'aaaaaaaa-1111-7aaa-8aaa-aaaaaaaaaaaa'
const ANALYST = { id: 'bbbbbbbb-2222-7bbb-8bbb-bbbbbbbbbbbb', name: 'Борис' }
const SQL = 'SELECT user_id AS unit_id, max(paid) AS value\nFROM shop.orders\nGROUP BY user_id'
const FIGURE = { data: [{ type: 'scatter', x: [1], y: [1] }], layout: { title: { text: 'x' } } }

const ROW = {
  variant: 'variant',
  n_control: 1000,
  n_treatment: 1000,
  control_mean: 0.1,
  treatment_mean: 0.125,
  absolute_diff: 0.025,
  relative_lift: 0.25,
  ci_low: 0.004,
  ci_high: 0.046,
  ci_level: 0.95,
  p_value: 0.012,
  p_adjusted: 0.012,
  significant: true,
  outcome: 'better',
}

const REPORT = {
  run_id: RUN_ID,
  test_id: TEST_ID,
  plan_version_id: TEST_IN_DESIGN.plan.id,
  source: 'warehouse',
  dataset: null,
  finished_at: '2026-12-21T10:00:00Z',
  alpha: 0.05,
  control: 'control',
  variants: ['variant'],
  groups: { control: 1000, variant: 1000 },
  verdict: {
    code: 'ship',
    variant: 'variant',
    winners: ['variant'],
    losers: [],
    guardrails_worse: {},
    powered: false,
    caveats: ['undersampled'],
  },
  metrics: [
    {
      metric_id: METRIC.id,
      name: METRIC.name,
      role: 'primary',
      metric_type: 'proportion',
      direction: 'up',
      method: {
        method: 'z_test_proportions',
        reason: 'proportion',
        correction: 'none',
        correction_reason: null,
      },
      comparisons: [ROW],
      outliers: null,
      dynamics: { skipped: 'no_day' },
    },
  ],
  checks: [
    {
      code: 'srm',
      status: 'ok',
      facts: { p_value: 0.8, alpha: 0.001, has_srm: false, groups: { control: 1000 } },
    },
    { code: 'sample', status: 'warning', facts: { planned_per_group: 4000, reached: 0.25 } },
    { code: 'balance', status: 'unavailable', facts: { reason: 'no_pre_period' } },
  ],
  segments: [],
  instructions: [],
  instructions_confirmed_by: null,
  instructions_confirmed_at: null,
  data_deviations: [
    {
      code: 'undersampled',
      facts: { planned_per_group: 4000, smallest_group: 1000, reached: 0.25 },
      answer: 'continue',
      answered_by: { id: ME.id, name: ME.name },
      answered_at: '2026-12-21T09:00:00Z',
    },
  ],
  queries: [
    {
      metric_id: METRIC.id,
      metric_name: METRIC.name,
      status: 'done',
      sql: SQL,
      params: {},
      elapsed_ms: 1200,
      result_rows: 2000,
      estimate_bytes: null,
      estimate_cost: null,
      run_by: { id: ME.id, name: ME.name },
      cost_confirmed_by: ANALYST,
      cost_confirmed_at: '2026-12-21T08:00:00Z',
      columns: [{ name: 'unit_id' }, { name: 'variant' }, { name: 'value' }],
      facts: { units: 2000 },
      finished_at: '2026-12-21T08:01:00Z',
    },
  ],
  charts: { [`effect:${METRIC.id}`]: FIGURE },
  extra_checks: [] as unknown[],
  review: {
    reviewers: [ANALYST],
    can_decide: false,
    needs_early_confirmation: false,
    history: [] as unknown[],
  },
}

const CHECK = {
  run_id: 'cccccccc-3333-7ccc-8ccc-cccccccccccc',
  status: 'done',
  request: 'А если без первых двух дней?',
  requested_by: { id: ME.id, name: ME.name },
  created_at: '2026-12-22T10:00:00Z',
  finished_at: '2026-12-22T10:01:00Z',
  variations: [{ type: 'window', drop_first_days: 2, drop_last_days: 0, instruction: '' }],
  questions: ['undersampled'],
  verdict: { code: 'ship' },
  groups: { control: 900, variant: 900 },
  metrics: [
    {
      metric_id: METRIC.id,
      name: METRIC.name,
      role: 'primary',
      metric_type: 'proportion',
      comparisons: [{ ...ROW, absolute_diff: 0.02, relative_lift: 0.2 }],
    },
  ],
  error_code: '',
}

function routes(permissions: string[], report: Handler): Record<string, Handler> {
  return {
    ...DESIGN_ROUTES,
    'GET /api/v1/auth/me': {
      status: 200,
      body: { ...ME, permissions: [...ME.permissions, 'tests.view', ...permissions] },
    },
    [`GET ${API}`]: {
      status: 200,
      body: { ...TEST_IN_DESIGN, status: 'conclusion_review', can_edit: false },
    },
    [`GET ${API}/report`]: report,
    'GET /api/v1/catalog/metrics?include_archived=true': {
      status: 200,
      body: { metrics: [METRIC] },
    },
  }
}

describe('[stage8] отчёт (S12, S12b)', () => {
  it('продакт видит вердикт простыми словами и главные цифры', async () => {
    stubEventSource()
    stubApi(routes([], { status: 200, body: REPORT }))
    renderApp({ path: PATH })

    await screen.findByRole('heading', { level: 1, name: TEST_DETAIL.name })
    const verdict = await screen.findByLabelText('Вердикт')
    expect(within(verdict).getByText('Раскатывать')).toBeInTheDocument()
    expect(
      within(verdict).getByText(
        'Выкатывать вариант «variant»: «Конверсия в заказ» изменилась на +2.5 п.п. (+25 %), и защитные метрики не ухудшились.',
      ),
    ).toBeInTheDocument()
    expect(within(verdict).getByText('Оговорки: Выборка меньше плановой.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Для команды' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.getByText(/10 % → 12.5 % · лучше/)).toBeInTheDocument()
    expect(
      screen.getByText('Против плана — 1 изменение: подробности в режиме «Подробно».'),
    ).toBeInTheDocument()
    // Подробный отчёт — по кнопке, не по умолчанию.
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('аналитику — подробно: таблица, метод с причиной, ответ на вопрос с автором', async () => {
    stubEventSource()
    stubApi(routes(['tests.review'], { status: 200, body: REPORT }))
    renderApp({ path: PATH })

    const table = await screen.findByRole('table')
    expect(within(table).getByText('+2.5 п.п. (+25 %)')).toBeInTheDocument()
    expect(within(table).getByText('95 %: +0.4 п.п. … +4.6 п.п.')).toBeInTheDocument()
    expect(within(table).getByText('0.012 *')).toBeInTheDocument()
    expect(screen.getByText(/z-тест двух долей — метрика — доля единиц/)).toBeInTheDocument()
    const deviations = screen.getByRole('region', { name: 'Отклонения от плана' })
    expect(within(deviations).getByText('Ответ: Продолжить с оговоркой — Анна')).toBeInTheDocument()
    expect(screen.getByRole('figure', { name: 'Эффект: Конверсия в заказ' })).toBeInTheDocument()
    // Без дня в SQL метрики динамики нет — и отчёт говорит почему.
    expect(
      screen.getByText(
        'Динамики по дням нет: SQL метрики «Конверсия в заказ» не возвращает колонку day.',
      ),
    ).toBeInTheDocument()
  })

  it('вкладки: проверки с «почему важно» и формулой, запросы с SQL и людьми', async () => {
    stubEventSource()
    stubApi(routes(['tests.review'], { status: 200, body: REPORT }))
    renderApp({ path: PATH })

    await screen.findByRole('table')
    expect(screen.getByText('Деление групп (SRM)')).toBeInTheDocument()
    expect(screen.getByText(/χ² = Σ/)).toBeInTheDocument()
    expect(screen.getByText('Баланс до теста')).toBeInTheDocument()
    expect(screen.getByText('недоступна')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('tab', { name: 'Запросы' }))
    expect(await screen.findByText(/max\(paid\) AS value/)).toBeInTheDocument()
    expect(
      screen.getByText(
        'Статус: выполнен · 1.2 с · строк 2000 · запустил(а) Анна · стоимость подтвердил(а) Борис',
      ),
    ).toBeInTheDocument()
  })

  it('проверка из чата — рядом с анализом и с пометкой «не замена метода плана»', async () => {
    stubEventSource()
    stubApi(routes(['tests.manage'], { status: 200, body: { ...REPORT, extra_checks: [CHECK] } }))
    renderApp({ path: PATH })

    const checks = await screen.findByRole('region', { name: 'Проверки по просьбе' })
    expect(within(checks).getByText(/не замена метода плана/)).toBeInTheDocument()
    expect(within(checks).getByText('«А если без первых двух дней?»')).toBeInTheDocument()
    expect(
      within(checks).getByText(/Конверсия в заказ, variant: \+2 п.п. \(\+20 %\)/),
    ).toBeInTheDocument()
    expect(within(checks).getByText('Оговорки: Выборка меньше плановой')).toBeInTheDocument()
    // Вывод по-прежнему по анализу: карточка вердикта не тронута.
    expect(within(screen.getByLabelText('Вердикт')).getByText('Раскатывать')).toBeInTheDocument()
    // Пока вывод на проверке, про отчёт можно спросить ассистента.
    expect(screen.getByRole('textbox', { name: 'Сообщение ассистенту' })).toBeInTheDocument()
  })

  it('подписавший план одобряет вывод; «выкатывать» после досрочной — с подтверждением', async () => {
    stubEventSource()
    const calls = stubApi({
      ...routes(['tests.review'], {
        status: 200,
        body: {
          ...REPORT,
          review: { ...REPORT.review, can_decide: true, needs_early_confirmation: true },
        },
      }),
      [`POST ${API}/conclusion/approve`]: { status: 200, body: {} },
    })
    renderApp({ path: PATH })

    expect(await screen.findByText('Проверяет: Борис')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Одобрить вывод' }))
    const dialog = within(screen.getByRole('dialog'))
    const send = dialog.getByRole('button', { name: 'Одобрить вывод' })
    expect(send).toBeDisabled()
    await userEvent.click(dialog.getByRole('checkbox'))
    await userEvent.click(send)
    await waitFor(() =>
      expect(calls.find((call) => call.path.endsWith('/conclusion/approve'))?.body).toEqual({
        run_id: RUN_ID,
        comment: '',
        confirm_early_ship: true,
      }),
    )
  })

  it('возврат с вопросом: вопрос обязателен и виден в истории', async () => {
    stubEventSource()
    const calls = stubApi({
      ...routes(['tests.review'], {
        status: 200,
        body: {
          ...REPORT,
          review: {
            ...REPORT.review,
            can_decide: true,
            history: [
              {
                decision: 'returned',
                comment: 'Проверьте iOS отдельно',
                reviewer: ANALYST,
                run_id: RUN_ID,
                created_at: '2026-12-21T12:00:00Z',
              },
            ],
          },
        },
      }),
      [`POST ${API}/conclusion/return`]: { status: 200, body: {} },
    })
    renderApp({ path: PATH })

    expect(await screen.findByText('Вывод возвращён с вопросом — Борис')).toBeInTheDocument()
    expect(screen.getByText('Проверьте iOS отдельно')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Вернуть с вопросом' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByRole('button', { name: 'Вернуть' })).toBeDisabled()
    await userEvent.type(dialog.getByLabelText('Вопрос к анализу'), 'А без выбросов?')
    await userEvent.click(dialog.getByRole('button', { name: 'Вернуть' }))
    await waitFor(() =>
      expect(calls.find((call) => call.path.endsWith('/conclusion/return'))?.body).toEqual({
        run_id: RUN_ID,
        comment: 'А без выбросов?',
      }),
    )
  })

  it('продакт не видит кнопок решения по выводу', async () => {
    stubEventSource()
    stubApi(routes([], { status: 200, body: REPORT }))
    renderApp({ path: PATH })

    await screen.findByLabelText('Вердикт')
    expect(screen.getByText('Проверка вывода')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Одобрить вывод' })).not.toBeInTheDocument()
  })

  it('пока анализа нет — честное «появится позже», а не ошибка', async () => {
    stubEventSource()
    stubApi(routes([], { status: 404, body: { code: 'not_found', message: 'Не найдено' } }))
    renderApp({ path: PATH })

    expect(await screen.findByText('Отчёт появится, когда анализ будет готов.')).toBeInTheDocument()
  })
})

describe('[stage8] решение команды (S14)', () => {
  function concluded(decision: object, more: Record<string, Handler> = {}) {
    const base = routes([], { status: 200, body: REPORT })
    return {
      ...base,
      [`GET ${API}`]: {
        status: 200,
        body: { ...TEST_IN_DESIGN, status: 'concluded', can_edit: false },
      },
      [`GET ${API}/decision`]: { status: 200, body: decision },
      [`GET ${API}/run`]: { status: 404, body: { code: 'not_found', message: '' } },
      ...more,
    }
  }
  const OPEN = {
    can_decide: true,
    ship_needs_analyst: false,
    duration_days: 14,
    extension_pending: false,
    history: [],
  }

  it('продление: новый срок длиннее нынешнего и обоснование', async () => {
    stubEventSource()
    const calls = stubApi(concluded(OPEN, { [`POST ${API}/decision`]: { status: 201, body: {} } }))
    renderApp({ path: PATH })

    await userEvent.click(await screen.findByRole('radio', { name: 'Продлить тест' }))
    const submit = screen.getByRole('button', { name: 'Зафиксировать решение' })
    expect(submit).toBeDisabled()
    const days = screen.getByLabelText('Новый срок теста, дней (сейчас 14)')
    await userEvent.clear(days)
    await userEvent.type(days, '28')
    await userEvent.type(screen.getByLabelText('Обоснование'), 'Мало данных')
    await userEvent.click(submit)
    await waitFor(() =>
      expect(
        calls.find((call) => call.path.endsWith('/decision') && call.method === 'POST')?.body,
      ).toEqual({
        run_id: RUN_ID,
        kind: 'extend',
        reason: 'Мало данных',
        duration_days: 28,
      }),
    )
  })

  it('после досрочной остановки «выкатить» закрыто для продакта', async () => {
    stubEventSource()
    stubApi(concluded({ ...OPEN, ship_needs_analyst: true }))
    renderApp({ path: PATH })

    expect(await screen.findByRole('radio', { name: 'Выкатить на 100 %' })).toBeDisabled()
    expect(
      screen.getByText('Тест остановлен досрочно: «выкатить» решает аналитик.'),
    ).toBeInTheDocument()
  })

  it('принятое решение — в истории с обоснованием, формы нет', async () => {
    stubEventSource()
    stubApi(
      concluded({
        ...OPEN,
        can_decide: false,
        history: [
          {
            id: 'dddddddd-4444-7ddd-8ddd-dddddddddddd',
            kind: 'no_ship',
            reason: 'Эффекта нет',
            decided_by: { id: ME.id, name: ME.name },
            analysis_run_id: RUN_ID,
            plan_change_id: null,
            created_at: '2026-12-22T12:00:00Z',
          },
        ],
      }),
    )
    renderApp({ path: PATH })

    expect(await screen.findByText(`Не выкатывать — ${ME.name}`)).toBeInTheDocument()
    expect(screen.getByText('Эффекта нет')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Зафиксировать решение' })).not.toBeInTheDocument()
  })
})

// --- S17: решённый тест, общий для этапов 8 и 9 ---

const DECIDED = {
  can_decide: false,
  ship_needs_analyst: false,
  duration_days: 14,
  extension_pending: false,
  history: [
    {
      id: 'dddddddd-4444-7ddd-8ddd-dddddddddddd',
      kind: 'no_ship',
      reason: 'Эффекта нет',
      decided_by: { id: ME.id, name: ME.name },
      analysis_run_id: RUN_ID,
      plan_change_id: null,
      created_at: '2026-12-22T12:00:00Z',
    },
  ],
}
const RUN = {
  timezone: 'Europe/Moscow',
  today: '2026-12-22',
  planned_start: '2026-12-01',
  started_on: '2026-12-01',
  planned_stop: '2026-12-15',
  duration_days: 14,
  stopped_at: '2026-12-10T09:00:00Z',
  stop_reason: 'harm',
  stop_details: 'Упали платежи',
  decision_overdue: false,
  can_manage: false,
  can_decide: false,
  can_withdraw: false,
  changes: [
    {
      id: 'c1',
      status: 'returned',
      reason: 'Продлить',
      requested_by: ME.id,
      base_number: 2,
      number: 3,
      version_id: 'v3',
      planned_stop: '2027-01-04',
      diff: [],
      created_at: '2026-12-05T09:00:00Z',
      closed_at: '2026-12-06T09:00:00Z',
    },
  ],
}
const TASK = {
  revision: 2,
  flag_key: 'green-button',
  summary: 'Зелёная кнопка в варианте B',
  logging: 'exposure: user_id, variant, ts',
  acceptance: 'Флаг выключается без релиза',
  parameters: null,
  outdated: false,
  can_edit: false,
  updated_by: ME.id,
  updated_at: '2026-12-01T10:00:00Z',
}
const approval = (kind: string, decision: string, comment: string) => ({
  id: `${kind}-${decision}`,
  kind,
  decision,
  reviewer_id: ANALYST_ID,
  plan_version_id: PLAN_VERSION.id,
  comment,
  field_refs: [],
  analysis_run_id: kind === 'conclusion' ? RUN_ID : null,
  created_at: '2026-12-20T10:00:00Z',
})

function decided(): Record<string, Handler> {
  return {
    ...routes([], { status: 200, body: REPORT }),
    [`GET ${API}`]: {
      status: 200,
      body: { ...TEST_IN_DESIGN, status: 'decided', can_edit: false },
    },
    [`GET ${API}/decision`]: { status: 200, body: DECIDED },
    [`GET ${API}/run`]: { status: 200, body: RUN },
    [`GET ${API}/dev-task`]: { status: 200, body: TASK },
    [`GET ${API}/review`]: {
      status: 200,
      body: {
        ...REVIEW,
        approvals: [
          approval('design', 'approved', ''),
          approval('conclusion', 'returned', 'Почему без первых дней?'),
          approval('conclusion', 'approved', ''),
        ],
      },
    },
  }
}

describe('[stage8] карточка завершённого теста (S17)', () => {
  it('итог сверху, ход теста и задача — только для чтения', async () => {
    stubEventSource()
    stubApi(decided())
    renderApp({ path: PATH })

    expect(await screen.findByText(`Не выкатывать — ${ME.name}`)).toBeInTheDocument()
    expect(screen.getByText('Эффекта нет')).toBeInTheDocument()
    // Решение — первым, до вердикта: карточку открывают ради итога.
    const decision = screen.getByRole('heading', { name: 'Решение команды' })
    const verdict = screen.getByLabelText('Вердикт')
    expect(decision.compareDocumentPosition(verdict)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)

    const record = await screen.findByRole('region', { name: 'Ход теста' })
    expect(await within(record).findByText('Сбой или вред')).toBeInTheDocument()
    expect(within(record).getByText('Упали платежи')).toBeInTheDocument()
    expect(within(record).getByText(/отказано/)).toBeInTheDocument()
    expect(await within(record).findByText('Зелёная кнопка в варианте B')).toBeInTheDocument()

    // Ни одной кнопки действия: ни решения, ни чата, ни правки задачи.
    expect(screen.queryByRole('button', { name: 'Зафиксировать решение' })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Сообщение ассистенту' })).not.toBeInTheDocument()
    for (const field of within(record).getAllByRole('textbox')) {
      expect(field.matches(':disabled, [readonly]')).toBe(true)
    }
  })

  it('в истории плана видно, под чем подписались: дизайн, возврат и одобрение вывода', async () => {
    stubEventSource()
    stubApi(decided())
    renderApp({ path: PATH })

    const history = await screen.findByRole('list', { name: 'История плана' })
    expect(await within(history).findByText('Борис: дизайн одобрен')).toBeInTheDocument()
    expect(
      within(history).getByText('Борис: вывод возвращён: Почему без первых дней?'),
    ).toBeInTheDocument()
    expect(within(history).getByText('Борис: вывод одобрен')).toBeInTheDocument()
  })
})

describe('[stage9] полная история теста (H1, S17)', () => {
  const SECOND_RUN = 'aaaaaaaa-2222-7aaa-8aaa-aaaaaaaaaaaa'
  const event = (kind: string, at: string, fields: Record<string, unknown>) => ({
    id: `${kind}-${at}`,
    kind,
    at,
    actor_id: ANALYST_ID,
    plan_version: null,
    approval_kind: null,
    approval_decision: null,
    comment: '',
    run_id: null,
    purpose: null,
    status: null,
    verdict: null,
    request: '',
    queries: [],
    decision: null,
    reason: '',
    ...fields,
  })
  const TIMELINE = [
    event('plan_version', '2026-11-20T10:00:00Z', { plan_version: 2 }),
    event('approval', '2026-11-21T10:00:00Z', {
      approval_kind: 'design',
      approval_decision: 'approved',
      plan_version: 2,
    }),
    event('analysis', '2026-12-16T10:00:00Z', {
      run_id: RUN_ID,
      purpose: 'analysis',
      status: 'done',
      verdict: 'no_effect',
      queries: [{ id: 'q1', status: 'done', sql: SQL }],
    }),
    event('approval', '2026-12-17T10:00:00Z', {
      approval_kind: 'conclusion',
      approval_decision: 'returned',
      comment: 'Почему без первых дней?',
      run_id: RUN_ID,
    }),
    event('analysis', '2026-12-18T10:00:00Z', {
      run_id: SECOND_RUN,
      purpose: 'analysis',
      status: 'done',
      verdict: 'no_effect',
    }),
    event('approval', '2026-12-19T10:00:00Z', {
      approval_kind: 'conclusion',
      approval_decision: 'approved',
      run_id: SECOND_RUN,
    }),
    event('decision', '2026-12-22T12:00:00Z', {
      actor_id: ME.id,
      decision: 'no_ship',
      reason: 'Эффекта нет',
      run_id: SECOND_RUN,
    }),
  ]

  it('оба прогона, возврат с вопросом, запросы и решение — по порядку', async () => {
    stubEventSource()
    stubApi({ ...decided(), [`GET ${API}/timeline`]: { status: 200, body: TIMELINE } })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    const list = await screen.findByRole('list', { name: 'Полная история' })
    const items = await within(list).findAllByRole('listitem')
    expect(items).toHaveLength(TIMELINE.length)
    expect(items[0]).toHaveTextContent('Версия плана 2 — Борис')
    expect(items[1]).toHaveTextContent('Борис: дизайн одобрен')
    expect(items[2]).toHaveTextContent('Анализ по плану — Борис · готов · Эффекта нет')
    expect(items[3]).toHaveTextContent('Борис: вывод возвращён')
    expect(items[3]).toHaveTextContent('Почему без первых дней?')
    expect(items[4]).toHaveTextContent('Анализ по плану — Борис')
    expect(items[5]).toHaveTextContent('Борис: вывод одобрен')
    expect(items[6]).toHaveTextContent(`Не выкатывать — ${ME.name}`)
    expect(items[6]).toHaveTextContent('Эффекта нет')

    // Выполненный SQL — под спойлером у своего прогона, только у первого.
    expect(within(items[4]!).queryByText('1 запрос')).not.toBeInTheDocument()
    await user.click(within(items[2]!).getByText('1 запрос'))
    expect(within(items[2]!).getByText(/FROM shop\.orders/)).toBeVisible()
  })
})
