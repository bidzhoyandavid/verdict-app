import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  apiError,
  EXAMPLE,
  EXAMPLE_CARD,
  EXAMPLE_VERSION,
  EXAMPLES_ROUTES,
  type Handler,
  ME,
  RUN_ID,
  stubApi,
} from '@/test/api'
import { renderApp } from '@/test/render'

async function openCard(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'Открыть' }))
  return screen.findByRole('dialog')
}

describe('[stage3] библиотека запросов (S5)', () => {
  it('показывает пример, его таблицы и статус SQL', async () => {
    stubApi(EXAMPLES_ROUTES)
    renderApp({ path: '/settings/queries' })

    expect(await screen.findByText('Заказы по дням')).toBeInTheDocument()
    expect(screen.getByText('shop.orders')).toBeInTheDocument()
    expect(screen.getByText('Нужна проверка')).toBeInTheDocument()
    expect(screen.getByText(/Версий SQL: 2/)).toBeInTheDocument()
  })

  it('пустая библиотека подсказывает, с чего начать', async () => {
    stubApi({
      ...EXAMPLES_ROUTES,
      'GET /api/v1/catalog/examples?include_archived=false': {
        status: 200,
        body: { examples: [] },
      },
    })
    renderApp({ path: '/settings/queries' })

    expect(await screen.findByText(/Добавьте 2–3 запроса в стиле компании/)).toBeInTheDocument()
  })

  it('поиск идёт по названию и по таблицам', async () => {
    stubApi(EXAMPLES_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const search = await screen.findByLabelText('Поиск по названию и таблицам')
    await user.type(search, 'shop.orders')
    expect(screen.getByText('Заказы по дням')).toBeInTheDocument()

    await user.clear(search)
    await user.type(search, 'воронка')
    expect(screen.getByText('Ничего не нашлось.')).toBeInTheDocument()
  })

  it('предложение из теста можно принять или отклонить', async () => {
    const proposed = {
      ...EXAMPLE,
      status: 'proposed',
      origin: { test_id: '11111111-1111-7111-8111-111111111111' },
    }
    const calls = stubApi({
      ...EXAMPLES_ROUTES,
      'GET /api/v1/catalog/examples?include_archived=false': {
        status: 200,
        body: { examples: [proposed] },
      },
      [`POST /api/v1/catalog/examples/${EXAMPLE.id}/decline`]: {
        status: 200,
        body: { ...EXAMPLE_CARD, status: 'archived' },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    expect(await screen.findByText(/пришло из теста/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Принять' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Отклонить' }))
    expect(calls.some((call) => call.path.endsWith('/decline'))).toBe(true)
  })

  it('продакт предлагает пример, но каталог не меняет', async () => {
    stubApi({
      ...EXAMPLES_ROUTES,
      'GET /api/v1/auth/me': {
        status: 200,
        body: { ...ME, role: 'product', permissions: ['company.view', 'catalog.propose'] },
      },
    })
    renderApp({ path: '/settings/queries' })

    expect(await screen.findByRole('button', { name: 'Предложить пример' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'В архив' })).not.toBeInTheDocument()
  })
})

describe('[stage3] пример запроса: версии и разница (S5b)', () => {
  it('новый пример уходит с подключением, таблицы разбирает сервер', async () => {
    const calls = stubApi({
      ...EXAMPLES_ROUTES,
      'POST /api/v1/catalog/examples': { status: 201, body: EXAMPLE_CARD },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    await user.click(await screen.findByRole('button', { name: 'Добавить пример' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Таблицы разберёт сервер/)).toBeVisible()

    await user.type(within(dialog).getByLabelText('Название'), 'Заказы по дням')
    await user.type(within(dialog).getByLabelText('Когда применять'), 'Нужна динамика')
    await user.type(within(dialog).getByLabelText('SQL'), 'SELECT date FROM shop.orders')
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    const saved = calls.find((call) => call.method === 'POST')
    expect(saved?.body).toMatchObject({
      title: 'Заказы по дням',
      when_to_use: 'Нужна динамика',
      sql: 'SELECT date FROM shop.orders',
    })
    expect(saved?.body).not.toHaveProperty('tables')
  })

  it('без активного подключения пример не сохранить', async () => {
    stubApi({
      ...EXAMPLES_ROUTES,
      'GET /api/v1/warehouse/connections': { status: 200, body: { connections: [] } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    await user.click(await screen.findByRole('button', { name: 'Добавить пример' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Нужно активное подключение/)).toBeVisible()
    expect(within(dialog).getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })

  it('карточка показывает версии, а разницу считает сервер', async () => {
    stubApi(EXAMPLES_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const dialog = await openCard(user)
    expect(within(dialog).getByText('Версия 2')).toBeInTheDocument()
    expect(within(dialog).getByText('Версия 1')).toBeInTheDocument()

    await user.click(
      within(dialog).getAllByRole('button', {
        name: 'Разница с прошлой версией',
      })[0] as HTMLElement,
    )
    expect(await within(dialog).findByText('Разница с версией 1')).toBeInTheDocument()
    expect(within(dialog).getByText(/\+ GROUP BY date/)).toBeInTheDocument()
  })

  it('новая версия примера уходит на сервер', async () => {
    const calls = stubApi({
      ...EXAMPLES_ROUTES,
      [`POST /api/v1/catalog/examples/${EXAMPLE.id}/versions`]: {
        status: 201,
        body: EXAMPLE_VERSION,
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const dialog = await openCard(user)
    await user.type(
      within(dialog).getByLabelText('SQL', { selector: '#example-new-sql' }),
      'SELECT 1',
    )
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить версию' }))

    const saved = calls.find((call) => call.path.endsWith('/versions'))
    expect(saved?.body).toMatchObject({ sql: 'SELECT 1' })
  })

  it('переименование уходит отдельным запросом', async () => {
    const calls = stubApi({
      ...EXAMPLES_ROUTES,
      [`PATCH /api/v1/catalog/examples/${EXAMPLE.id}`]: { status: 200, body: EXAMPLE_CARD },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const dialog = await openCard(user)
    const field = within(dialog).getByLabelText('Название')
    await user.clear(field)
    await user.type(field, 'Заказы по неделям')
    await user.click(within(dialog).getByRole('button', { name: 'Переименовать' }))

    const renamed = calls.find((call) => call.method === 'PATCH')
    expect(renamed?.body).toEqual({ title: 'Заказы по неделям' })
  })

  it('версию примера проверяют на данных теми же двумя шагами', async () => {
    const run = {
      id: RUN_ID,
      status: 'done',
      object_type: 'example_version',
      object_id: EXAMPLE_VERSION.id,
      estimate_rows: 1200,
      estimate_bytes: null,
      estimate_cost: 1,
      over_limit: false,
      needs_confirmation: false,
      result_rows: 7,
      result_shape: { columns: [{ name: 'date', type: 'date' }] },
      result_aggregates: { rows: 7 },
      elapsed_ms: 90,
      error_code: '',
      created_at: '2026-12-17T10:00:00Z',
      finished_at: '2026-12-17T10:00:02Z',
    }
    const routes: Record<string, Handler> = {
      ...EXAMPLES_ROUTES,
      [`POST /api/v1/catalog/example-versions/${EXAMPLE_VERSION.id}/checks`]: {
        status: 202,
        body: { ...run, status: 'estimated', result_aggregates: {} },
      },
      [`GET /api/v1/catalog/checks/${RUN_ID}`]: { status: 200, body: run },
    }
    stubApi(routes)
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const dialog = await openCard(user)
    await user.click(within(dialog).getByRole('button', { name: 'Проверить на данных' }))
    await user.click(within(dialog).getByRole('button', { name: 'Оценить и выполнить' }))

    expect(await within(dialog).findByText(/строк к прочтению: 1200/)).toBeInTheDocument()
    expect(await within(dialog).findByText(/Запрос выполнен/)).toBeInTheDocument()
    expect(within(dialog).getByText('Строк в ответе: 7')).toBeInTheDocument()
  })

  it('отказ сервера виден человеку', async () => {
    stubApi({
      ...EXAMPLES_ROUTES,
      [`POST /api/v1/catalog/examples/${EXAMPLE.id}/versions`]: apiError(
        422,
        'sql_not_read_only',
        'Запрос меняет данные: разрешено только чтение.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/queries' })

    const dialog = await openCard(user)
    await user.type(
      within(dialog).getByLabelText('SQL', { selector: '#example-new-sql' }),
      'DELETE FROM shop.orders',
    )
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить версию' }))

    expect(await within(dialog).findByText(/разрешено только чтение/)).toBeInTheDocument()
  })
})
