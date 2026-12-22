import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ANALYST_ID,
  apiError,
  board,
  CHAT,
  DESIGN_ROUTES,
  type Handler,
  ME,
  METRIC,
  METRIC_CARD,
  PLAN_VERSION,
  REVIEW,
  stubApi,
  stubEventSource,
  TEST_CARD,
  TEST_ID,
  TEST_IN_DESIGN,
  TESTS_ROUTES,
} from '@/test/api'
import { renderApp } from '@/test/render'

const API = `/api/v1/tests/${TEST_ID}`
const TAKEN_AT = '2026-12-18T12:00:00Z'
const RUN = {
  id: 'run-1',
  status: 'done',
  source: 'baseline',
  sql: 'SELECT user_id AS unit_id, max(paid) AS value FROM shop.orders WHERE day >= {start} AND day < {end} GROUP BY user_id',
  params: {},
  estimate_rows: 5000,
  estimate_bytes: null,
  estimate_cost: null,
  over_limit: false,
  result_rows: 1,
  result_aggregates: { rows: 1, value: 0.15648286140089418, units: 28000 },
  plan_fields: { baseline_value: 0.2, units_per_day: 1000 },
  elapsed_ms: 12,
  error_code: '',
  created_at: TAKEN_AT,
  finished_at: TAKEN_AT,
}
const ANALYST = {
  ...ME,
  id: ANALYST_ID,
  name: 'Борис',
  role: 'analyst',
  permissions: ['company.view', 'tests.manage', 'tests.view', 'tests.review', 'query.confirm'],
}
/** Тест автора Анны на проверке: план готов, отправлен в пул. */
const SENT = {
  ...TEST_IN_DESIGN,
  status: 'design_review',
  column: 'design_review',
  can_edit: false,
  missing_answers: [],
}
const FREE = { can_take: true }
const MINE = { reviewer_id: ANALYST_ID, taken_at: TAKEN_AT, can_decide: true }

/** Открыть тест аналитиком. `review` меняется по ходу — как на сервере. */
function open(review: object, more: Record<string, Handler> = {}, test: object = SENT) {
  const events = stubEventSource()
  const calls = stubApi({
    ...DESIGN_ROUTES,
    'GET /api/v1/auth/me': { status: 200, body: ANALYST },
    [`GET ${API}`]: { status: 200, body: test },
    [`GET ${API}/review`]: () => ({ status: 200, body: { ...REVIEW, ...review } }),
    [`GET ${API}/baseline`]: { status: 200, body: [] },
    [`GET /api/v1/catalog/metrics/${METRIC.id}`]: { status: 200, body: METRIC_CARD },
    ...more,
  })
  const sent = (method: string, path: string) =>
    calls.find((call) => call.method === method && call.path === `${API}${path}`)
  const user = userEvent.setup()
  return { events, calls, sent, user, ...renderApp({ path: `/tests/${TEST_ID}` }) }
}

describe('[stage5] кто и что видит на S9', () => {
  it('«Взять в работу» открывает план для правки и решение', async () => {
    const review: Record<string, unknown> = { ...FREE, comment: 'Посмотрите эффект' }
    const { user } = open(review, {
      [`POST ${API}/review/take`]: () => {
        Object.assign(review, MINE, { can_take: false })
        return { status: 200, body: SENT }
      },
    })

    expect(await screen.findByText(/Тест ждёт проверки/)).toBeInTheDocument()
    expect(screen.getByText('Посмотрите эффект')).toBeInTheDocument()
    expect(screen.getByLabelText('Ожидаемый эффект')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Одобрить дизайн' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Сообщение ассистенту')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Взять в работу' }))
    expect(await screen.findByRole('button', { name: 'Одобрить дизайн' })).toBeInTheDocument()
    expect(screen.getByText('Проверку ведёте вы.')).toBeInTheDocument()
    expect(screen.getByLabelText('Ожидаемый эффект')).toBeEnabled()
    expect(screen.getByLabelText('Сообщение ассистенту')).toBeInTheDocument()
  })

  it('опоздавший видит отказ и того, кто успел раньше', async () => {
    const review: Record<string, unknown> = { ...FREE }
    const { user } = open(review, {
      [`POST ${API}/review/take`]: () => {
        Object.assign(review, { can_take: false, reviewer_id: ME.id, taken_at: TAKEN_AT })
        return apiError(409, 'review_taken', 'Проверку уже взял аналитик.')
      },
    })
    await user.click(await screen.findByRole('button', { name: 'Взять в работу' }))
    expect(await screen.findByText('Проверку уже взял аналитик.')).toBeInTheDocument()
    expect(await screen.findByText('Дизайн проверяет Анна.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Взять в работу' })).not.toBeInTheDocument()
  })

  it('отправленный лично говорит об этом', async () => {
    open({ ...FREE, reviewer_id: ANALYST_ID })
    expect(await screen.findByText(/Автор отправил тест вам/)).toBeInTheDocument()
  })

  it('продакт и автор остаются на экране дизайна', async () => {
    const product = { ...ANALYST, role: 'product', permissions: ['tests.view', 'tests.manage'] }
    open({}, { 'GET /api/v1/auth/me': { status: 200, body: product } })
    expect(await screen.findByRole('list', { name: 'Шаги дизайна' })).toBeInTheDocument()
    expect(screen.queryByText('История плана')).not.toBeInTheDocument()
  })

  it('аналитик-автор видит свой тест экраном автора', async () => {
    open({}, {}, { ...SENT, author_id: ANALYST_ID })
    expect(await screen.findByRole('list', { name: 'Шаги дизайна' })).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Отозвать с проверки' })).toBeInTheDocument()
  })
})

describe('[stage5] решение аналитика (S9b)', () => {
  it('одобряет версию с экрана и возвращается на доску', async () => {
    const { user, sent, router } = open(MINE, {
      [`POST ${API}/review/approve`]: { status: 200, body: {} },
    })
    await user.click(await screen.findByRole('button', { name: 'Одобрить дизайн' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/Версия 2 станет окончательной/)).toBeInTheDocument()
    await user.type(dialog.getByLabelText(/Комментарий автору/), 'Хороший план')
    await user.click(dialog.getByRole('button', { name: 'Одобрить дизайн' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    expect(sent('POST', '/review/approve')?.body).toEqual({
      version_id: PLAN_VERSION.id,
      comment: 'Хороший план',
    })
  })

  it('не даёт одобрить без проверенного SQL и с несохранённой правкой', async () => {
    const { user } = open({
      ...MINE,
      attention: [{ code: 'metric_sql_unverified', level: 'blocker', details: {} }],
    })
    expect(await screen.findByRole('link', { name: 'Открыть каталог метрик' })).toHaveAttribute(
      'href',
      '/settings/metrics',
    )
    await user.type(screen.getByLabelText('Критерий решения'), 'Рост')
    await user.click(screen.getByRole('button', { name: 'Одобрить дизайн' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/сначала проверьте его в каталоге/)).toBeInTheDocument()
    expect(dialog.getByText(/несохранённые правки/)).toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Одобрить дизайн' })).toBeDisabled()
  })

  it('SQL подписали на другом экране — по возвращении запрета уже нет', async () => {
    const review: Record<string, unknown> = {
      ...MINE,
      attention: [{ code: 'metric_sql_unverified', level: 'blocker', details: {} }],
    }
    const { router } = open(review)
    expect(await screen.findByText(/Мешает одобрить/)).toBeInTheDocument()
    await router.navigate('/tests')
    expect(await screen.findByRole('heading', { level: 1, name: 'Тесты' })).toBeInTheDocument()
    review.attention = []
    await router.navigate(`/tests/${TEST_ID}`)
    expect(await screen.findByText('Типовых рисков в плане не найдено.')).toBeInTheDocument()
  })

  it('возвращает с обязательным комментарием и отмеченными полями', async () => {
    const { user, sent, router } = open(MINE, {
      [`POST ${API}/review/return`]: { status: 200, body: {} },
    })
    await user.click(await screen.findByRole('button', { name: 'Вернуть с комментарием' }))
    const dialog = within(screen.getByRole('dialog'))
    const send = dialog.getByRole('button', { name: 'Вернуть' })
    expect(send).toBeDisabled()
    await user.type(dialog.getByLabelText('Что исправить'), 'Эффект завышен')
    await user.click(dialog.getByLabelText('Ожидаемый эффект'))
    await user.click(dialog.getByLabelText('Гипотеза'))
    await user.click(dialog.getByLabelText('Гипотеза'))
    await user.click(send)

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    expect(sent('POST', '/review/return')?.body).toEqual({
      version_id: PLAN_VERSION.id,
      comment: 'Эффект завышен',
      field_refs: ['expected_effect'],
    })
  })

  it('отказ сервера виден в окне, тест остаётся на экране', async () => {
    const { user, router } = open(MINE, {
      [`POST ${API}/review/approve`]: apiError(409, 'plan_version_stale', 'План изменился.'),
    })
    await user.click(await screen.findByRole('button', { name: 'Одобрить дизайн' }))
    const dialog = within(screen.getByRole('dialog'))
    await user.click(dialog.getByRole('button', { name: 'Одобрить дизайн' }))
    expect(await dialog.findByText('План изменился.')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/tests/${TEST_ID}`)
  })
})

describe('[stage5] правки аналитика', () => {
  it('правка плана уходит к версии, которая на экране', async () => {
    const { user, sent } = open(MINE, {
      [`PATCH ${API}/review/plan`]: { status: 200, body: {} },
    })
    const effect = await screen.findByLabelText('Ожидаемый эффект')
    await user.clear(effect)
    await user.type(effect, '0.05')
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))
    await waitFor(() =>
      expect(sent('PATCH', '/review/plan')?.body).toEqual({
        version_id: PLAN_VERSION.id,
        fields: {},
        answers: { expected_effect: 0.05 },
      }),
    )
  })

  it('история показывает решения и отличия версии', async () => {
    const returned = {
      id: 'a1',
      kind: 'design',
      decision: 'returned',
      reviewer_id: ANALYST_ID,
      plan_version_id: PLAN_VERSION.id,
      comment: 'Эффект завышен',
      field_refs: [],
      created_at: TAKEN_AT,
    }
    const { user } = open(
      { ...MINE, approvals: [returned] },
      {
        [`GET ${API}/plan/changes?number=2&against=1`]: {
          status: 200,
          body: [{ group: 'plan', field: 'audience', before: 'Новые', after: 'Все' }],
        },
      },
    )
    const history = within(await screen.findByRole('list', { name: 'История плана' }))
    expect(await history.findByText(/Борис: дизайн возвращён: Эффект завышен/)).toBeInTheDocument()
    await user.click(history.getByRole('button', { name: 'Что изменилось в версии 2' }))
    expect(await history.findByRole('row', { name: 'Аудитория Новые Все' })).toBeInTheDocument()
  })
})

describe('[stage5] SQL базовых значений (R4)', () => {
  it('начинает с SQL метрики, выполняет и применяет к плану', async () => {
    let runs: object[] = []
    const { user, sent } = open(MINE, {
      [`GET ${API}/baseline`]: () => ({ status: 200, body: runs }),
      [`POST ${API}/baseline`]: () => {
        runs = [RUN]
        return { status: 202, body: RUN }
      },
      [`POST ${API}/baseline/run-1/apply`]: { status: 200, body: {} },
    })
    await user.click(await screen.findByRole('button', { name: 'Изменить SQL' }))
    const editor = screen.getByLabelText('SQL')
    await waitFor(() => expect(editor).toHaveValue(METRIC_CARD.versions[0]?.sql))
    await user.clear(editor)
    await user.type(editor, 'SELECT 1 AS unit_id, 1 AS value')
    await user.click(screen.getByRole('button', { name: 'Оценить и выполнить' }))

    const run = within(await screen.findByRole('region', { name: 'Последний запрос' }))
    expect(sent('POST', '/baseline')?.body).toEqual({
      sql: 'SELECT 1 AS unit_id, 1 AS value',
      start: null,
      end: null,
      experiment: '',
      exposure: '',
    })
    expect(run.getByText('Значение метрики: 0.156483')).toBeInTheDocument()
    await user.click(run.getByRole('button', { name: 'Применить к плану' }))
    await waitFor(() =>
      expect(sent('POST', '/baseline/run-1/apply')?.body).toEqual({ version_id: PLAN_VERSION.id }),
    )
  })

  it('дорогой запрос ждёт согласия человека', async () => {
    let status = 'needs_confirmation'
    const { user, sent } = open(MINE, {
      [`GET ${API}/baseline`]: () => ({
        status: 200,
        body: [{ ...RUN, status, over_limit: true, plan_fields: null }],
      }),
      [`POST ${API}/baseline/run-1/confirm`]: () => {
        status = 'running'
        return { status: 200, body: RUN }
      },
    })
    const run = within(await screen.findByRole('region', { name: 'Последний запрос' }))
    expect(run.queryByText('Запрос выполняется…')).not.toBeInTheDocument()
    await user.click(run.getByRole('button', { name: /Подтвер/ }))
    expect(await run.findByText('Запрос выполняется…')).toBeInTheDocument()
    expect(sent('POST', '/baseline/run-1/confirm')).toBeDefined()
  })

  it('негодный ответ в план не переносится', async () => {
    open(MINE, {
      [`GET ${API}/baseline`]: { status: 200, body: [{ ...RUN, plan_fields: null }] },
    })
    expect(await screen.findByText(/Эти числа в план не перенести/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Применить к плану' })).not.toBeInTheDocument()
  })

  it('удачный запрос сохраняется в библиотеку', async () => {
    const { user, sent } = open(MINE, {
      [`GET ${API}/baseline`]: { status: 200, body: [RUN] },
      [`POST ${API}/baseline/run-1/save`]: { status: 201, body: {} },
    })
    await user.click(await screen.findByRole('button', { name: 'Сохранить в библиотеку' }))
    await user.type(screen.getByLabelText('Название'), 'Оплаты за период')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))
    expect(await screen.findByText(/со статусом «предложен»/)).toBeInTheDocument()
    expect(sent('POST', '/baseline/run-1/save')?.body).toEqual({
      title: 'Оплаты за период',
      when_to_use: '',
    })
  })
})

describe('[stage5] ассистент на проверке (R3)', () => {
  const proposal = (versionId: string, name = 'propose_plan_change') => ({
    id: `p-${versionId}`,
    role: 'tool',
    text: JSON.stringify({
      status: 'proposed',
      version_id: versionId,
      fields: {},
      answers: { expected_effect: 0.03 },
      changes: [{ group: 'plan', field: 'expected_effect', before: 0.1, after: 0.03 }],
    }),
    context: { name, is_error: false },
    author_id: null,
    created_at: TAKEN_AT,
  })

  it('предложение применяет аналитик, а устаревшее — никто', async () => {
    const messages = [...CHAT.messages, proposal('old'), proposal(PLAN_VERSION.id)]
    const { user, sent } = open(MINE, {
      [`GET ${API}/messages`]: { status: 200, body: { ...CHAT, messages } },
      [`PATCH ${API}/review/plan`]: { status: 200, body: {} },
    })
    const chat = within(await screen.findByRole('list', { name: 'Ассистент' }))
    expect(await chat.findAllByRole('row', { name: 'Ожидаемый эффект 0.1 0.03' })).toHaveLength(2)
    expect(chat.getByText('Предложение к прежней версии плана.')).toBeInTheDocument()
    // Реплику автора аналитик видит под его именем, а не как свою.
    expect(await chat.findByText('Анна')).toBeInTheDocument()

    await user.click(chat.getByRole('button', { name: 'Применить правку' }))
    await waitFor(() =>
      expect(sent('PATCH', '/review/plan')?.body).toEqual({
        version_id: PLAN_VERSION.id,
        fields: {},
        answers: { expected_effect: 0.03 },
      }),
    )
  })

  it('обрезанный ответ и чужие инструменты в чат не попадают', async () => {
    const cut = { ...proposal('cut'), text: '{"status": "proposed", "version_id": "x"' }
    const messages = [...CHAT.messages, cut, proposal('other', 'run_query')]
    open(MINE, { [`GET ${API}/messages`]: { status: 200, body: { ...CHAT, messages } } })
    expect(await screen.findByText('Хотим проверить зелёную кнопку')).toBeInTheDocument()
    expect(screen.queryByText('Предложенная правка плана')).not.toBeInTheDocument()
  })
})

describe('[stage5] доска (S6)', () => {
  it('карточка называет автора и того, у кого тест сейчас', async () => {
    const card = { ...TEST_CARD, status: 'design_review', column: 'design_review' }
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': {
        status: 200,
        body: board({
          design: [TEST_CARD],
          design_review: [
            { ...card, id: 'one', name: 'Взят', waiting_on: [ANALYST_ID], turn: 'pool' },
            {
              ...card,
              id: 'pool',
              name: 'В пуле',
              waiting_on: [ANALYST_ID, 'other'],
              turn: 'pool',
            },
          ],
        }),
      },
    })
    renderApp({ path: '/tests' })
    expect(await screen.findByText('Сейчас у: Борис')).toBeInTheDocument()
    expect(screen.getByText('Сейчас у: любой аналитик команды')).toBeInTheDocument()
    expect(screen.getByText('Сейчас у: вас')).toBeInTheDocument()
    expect(screen.getAllByText('Автор: Анна')).toHaveLength(3)
  })

  it('«Ждут меня» уходит в запрос; пусто — не зовёт создавать первый тест', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests?waiting=true': { status: 200, body: board() },
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })
    await user.click(await screen.findByLabelText('Ждут меня'))
    expect(await screen.findByText('По этим фильтрам тестов нет.')).toBeInTheDocument()
  })
})
