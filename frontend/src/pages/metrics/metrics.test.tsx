import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  apiError,
  CATALOG_ROUTES,
  type Handler,
  METRIC,
  METRIC_CARD,
  PRODUCT_CATALOG_ROUTES,
  RUN_ID,
  stubApi,
  VERSION,
} from '@/test/api'
import { renderApp } from '@/test/render'

function checkRoutes(run: Record<string, unknown>, started: Record<string, unknown> = {}) {
  const estimated = {
    id: RUN_ID,
    status: 'estimated',
    object_type: 'metric_version',
    object_id: VERSION.id,
    estimate_rows: 5000,
    estimate_bytes: null,
    estimate_cost: 12.5,
    over_limit: false,
    needs_confirmation: false,
    result_rows: null,
    result_shape: {},
    result_aggregates: {},
    elapsed_ms: null,
    error_code: '',
    created_at: '2026-12-17T10:00:00Z',
    finished_at: null,
    ...started,
  }
  const routes: Record<string, Handler> = {
    [`POST /api/v1/catalog/versions/${VERSION.id}/checks`]: { status: 202, body: estimated },
    [`GET /api/v1/catalog/checks/${RUN_ID}`]: { status: 200, body: { ...estimated, ...run } },
  }
  return routes
}

async function openCard(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Открыть' }))
  return screen.findByRole('dialog')
}

describe('[stage3] каталог метрик (S4)', () => {
  it('показывает метрику, её статус SQL и число версий', async () => {
    stubApi(CATALOG_ROUTES)
    renderApp({ path: '/settings/metrics' })

    expect(await screen.findByText('Конверсия в заказ')).toBeInTheDocument()
    expect(screen.getByText(/Пользователь · Доля · выше/)).toBeInTheDocument()
    expect(screen.getByText('Нужна проверка')).toBeInTheDocument()
    expect(screen.getByText(/Версий SQL: 1/)).toBeInTheDocument()
  })

  it('пустой каталог подсказывает, с чего начать', async () => {
    stubApi({
      ...CATALOG_ROUTES,
      'GET /api/v1/catalog/metrics?include_archived=false': {
        status: 200,
        body: { metrics: [] },
      },
    })
    renderApp({ path: '/settings/metrics' })

    expect(await screen.findByText(/Добавьте 3–5 главных метрик/)).toBeInTheDocument()
  })

  it('продакт предлагает метрику, а менять каталог не может', async () => {
    const calls = stubApi(PRODUCT_CATALOG_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    expect(await screen.findByRole('button', { name: 'Предложить метрику' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Изменить' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'В архив' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Предложить метрику' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Предложение уходит владельцу или аналитику/)).toBeVisible()

    await user.type(within(dialog).getByLabelText('Название'), 'Удержание')
    await user.type(within(dialog).getByLabelText('Определение'), 'Доля вернувшихся')
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    const saved = calls.find((call) => call.method === 'POST')
    expect(saved?.path).toBe('/api/v1/catalog/metrics')
    expect(saved?.body).toMatchObject({
      name: 'Удержание',
      unit: 'user',
      metric_type: 'proportion',
    })
  })
})

describe('[stage3] метрика: форма и проверка на данных (S4b)', () => {
  it('карточка показывает версии SQL и найденные параметры', async () => {
    stubApi(CATALOG_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    expect(within(dialog).getByText('Версия 1')).toBeInTheDocument()
    expect(within(dialog).getByText(/Параметры: start, end/)).toBeInTheDocument()
    expect(within(dialog).getByText('Нужна проверка')).toBeInTheDocument()
  })

  it('новая версия SQL уходит на сервер с выбранным подключением', async () => {
    const calls = stubApi({
      ...CATALOG_ROUTES,
      [`POST /api/v1/catalog/metrics/${METRIC.id}/versions`]: { status: 201, body: VERSION },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.type(
      within(dialog).getByLabelText('Эталонный SQL'),
      'SELECT id AS unit_id, 1 AS value FROM shop.orders',
    )
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить версию SQL' }))

    const saved = calls.find((call) => call.path.endsWith('/versions'))
    expect(saved?.body).toMatchObject({ sql: 'SELECT id AS unit_id, 1 AS value FROM shop.orders' })
  })

  it('новая метрика сохраняется сразу с SQL из примера под её тип', async () => {
    const calls = stubApi({
      ...CATALOG_ROUTES,
      'POST /api/v1/catalog/metrics': { status: 201, body: METRIC_CARD },
      [`POST /api/v1/catalog/metrics/${METRIC.id}/versions`]: { status: 201, body: VERSION },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    await user.click(await screen.findByRole('button', { name: 'Добавить метрику' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Средний чек')
    await user.type(within(dialog).getByLabelText('Определение'), 'Выручка на заказ')
    await user.selectOptions(within(dialog).getByLabelText('Тип'), 'ratio')
    await user.click(within(dialog).getByRole('button', { name: 'Вставить пример' }))
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const version = calls.find((call) => call.path.endsWith('/versions'))
    expect(version?.body).toMatchObject({ sql: expect.stringContaining('AS denominator') })
  })

  it('SQL не принят — метрика не заводится второй раз', async () => {
    const calls = stubApi({
      ...CATALOG_ROUTES,
      'POST /api/v1/catalog/metrics': { status: 201, body: METRIC_CARD },
      [`PATCH /api/v1/catalog/metrics/${METRIC.id}`]: { status: 200, body: METRIC_CARD },
      [`POST /api/v1/catalog/metrics/${METRIC.id}/versions`]: apiError(
        400,
        'sql_parse',
        'Не удалось разобрать SQL.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    await user.click(await screen.findByRole('button', { name: 'Добавить метрику' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Конверсия')
    await user.type(within(dialog).getByLabelText('Определение'), 'Доля')
    await user.type(within(dialog).getByLabelText(/Эталонный SQL/), 'SELEC 1')
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))
    expect(await within(dialog).findByText(/Метрика сохранена, а SQL — нет/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    await waitFor(() => expect(calls.some((call) => call.method === 'PATCH')).toBe(true))
    expect(
      calls.filter((call) => call.method === 'POST' && call.path.endsWith('/metrics')),
    ).toHaveLength(1)
  })

  it('заглушки «Попросить ассистента» в карточке нет', async () => {
    stubApi(CATALOG_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    expect(
      within(dialog).queryByRole('button', { name: 'Попросить ассистента написать SQL' }),
    ).not.toBeInTheDocument()
  })

  it('проверка идёт в два шага: оценка, затем агрегаты от воркера', async () => {
    stubApi({
      ...CATALOG_ROUTES,
      ...checkRoutes({
        status: 'done',
        result_rows: 1,
        result_shape: { columns: [{ name: 'units', type: 'int' }] },
        result_aggregates: { units: 5000, null_share: 0 },
        elapsed_ms: 120,
        finished_at: '2026-12-17T10:00:03Z',
      }),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    expect(within(dialog).getByText(/проверяется запрос, а не считается метрика/)).toBeVisible()

    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))
    expect(await within(dialog).findByText(/строк к прочтению: 5000/)).toBeInTheDocument()
    expect(await within(dialog).findByText(/Запрос выполнен/)).toBeInTheDocument()
    expect(within(dialog).getByText('Единиц: 5 000')).toBeInTheDocument()
  })

  it('выше лимита компании проверка ждёт человека с правом', async () => {
    stubApi({
      ...CATALOG_ROUTES,
      ...checkRoutes(
        { status: 'needs_confirmation', over_limit: true, needs_confirmation: true },
        { status: 'needs_confirmation', over_limit: true, needs_confirmation: true },
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))

    expect(await within(dialog).findByText(/выше лимита компании/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Подтверждаю' })).toBeInTheDocument()
  })

  it('владельцу не предлагают отметить SQL проверенным', async () => {
    stubApi({
      ...CATALOG_ROUTES,
      ...checkRoutes({
        status: 'done',
        result_aggregates: { units: 10 },
        finished_at: '2026-12-17T10:00:03Z',
      }),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))

    expect(
      await within(dialog).findByText('Отметить проверенным может только аналитик.'),
    ).toBeInTheDocument()
    expect(
      within(dialog).queryByRole('button', { name: 'Отметить SQL проверенным' }),
    ).not.toBeInTheDocument()
  })

  it('аналитик подписывает проверенную версию', async () => {
    const calls = stubApi({
      ...CATALOG_ROUTES,
      'GET /api/v1/auth/me': {
        status: 200,
        body: {
          ...METRIC_CARD.me,
          permissions: ['company.view', 'catalog.manage', 'catalog.verify', 'connections.manage'],
        },
      },
      ...checkRoutes({
        status: 'done',
        result_aggregates: { units: 10 },
        finished_at: '2026-12-17T10:00:03Z',
      }),
      [`POST /api/v1/catalog/versions/${VERSION.id}/verify`]: {
        status: 200,
        body: { ...VERSION, verified_at: '2026-12-17T10:01:00Z' },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))
    await user.click(
      await within(dialog).findByRole('button', { name: 'Отметить SQL проверенным' }),
    )

    expect(calls.some((call) => call.path.endsWith('/verify'))).toBe(true)
    expect(await within(dialog).findByText('Версия отмечена проверенной.')).toBeInTheDocument()
  })

  it('отказ сервера показывается человеку', async () => {
    stubApi({
      ...CATALOG_ROUTES,
      [`POST /api/v1/catalog/versions/${VERSION.id}/checks`]: apiError(
        409,
        'check_needs_experiment',
        'Запрос ждёт идентификатор теста: укажите его для проверки.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/metrics' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))

    expect(await within(dialog).findByText(/ждёт идентификатор теста/)).toBeInTheDocument()
  })
})

describe('[stage9] ссылка из письма «Метрике нужна проверка» (S15)', () => {
  it('открывает карточку метрики сразу', async () => {
    stubApi(CATALOG_ROUTES)
    const { router } = renderApp({ path: `/settings/metrics?metric=${METRIC.id}` })

    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Версия 1')).toBeInTheDocument()
    expect(within(dialog).getByText('Нужна проверка')).toBeInTheDocument()

    // Закрыли — параметр уходит: «Назад» не откроет карточку снова.
    await userEvent.setup().keyboard('{Escape}')
    expect(router.state.location.search).toBe('')
  })
})
