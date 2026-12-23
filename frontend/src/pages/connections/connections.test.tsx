import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  apiError,
  CONNECTION,
  type Handler,
  ME,
  PASSED_REPORT,
  stubApi,
  WAREHOUSE_ROUTES,
} from '@/test/api'
import { renderApp } from '@/test/render'

const CHECK_ID = '77777777-7777-7777-8777-777777777777'

function checkRoutes(report: Record<string, unknown>, status = 'done'): Record<string, Handler> {
  return {
    'POST /api/v1/warehouse/checks': {
      status: 202,
      body: {
        id: CHECK_ID,
        status: 'pending',
        driver: 'postgres',
        report: { ok: false, read_only: false, catalog: [] },
        created_at: '2026-12-17T10:00:00Z',
        finished_at: null,
      },
    },
    [`GET /api/v1/warehouse/checks/${CHECK_ID}`]: {
      status: 200,
      body: {
        id: CHECK_ID,
        status,
        driver: 'postgres',
        report,
        created_at: '2026-12-17T10:00:00Z',
        finished_at: '2026-12-17T10:00:02Z',
      },
    },
  }
}

describe('[stage2] хранилище данных (S3)', () => {
  it('показывает подключения, состояние теста и число видимых таблиц', async () => {
    stubApi(WAREHOUSE_ROUTES)
    renderApp({ path: '/settings/connections' })

    expect(await screen.findByText('Витрина')).toBeInTheDocument()
    expect(screen.getByText(/PostgreSQL · db.example.com:5432 · shop/)).toBeInTheDocument()
    expect(screen.getByText(/Соединение есть/)).toBeInTheDocument()
    expect(screen.getByText(/Таблиц: 1/)).toBeInTheDocument()
  })

  it('тест подключения: результат приходит от воркера, до него сохранять нельзя', async () => {
    const calls = stubApi({ ...WAREHOUSE_ROUTES, ...checkRoutes(PASSED_REPORT) })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Добавить подключение' }))
    const dialog = await screen.findByRole('dialog')
    // Пока теста нет, «Сохранить» недоступно (правило 15.2).
    expect(within(dialog).getByRole('button', { name: 'Сохранить' })).toBeDisabled()

    await user.type(within(dialog).getByLabelText('Название'), 'Витрина')
    await user.type(within(dialog).getByLabelText('Хост'), 'db.example.com')
    await user.type(within(dialog).getByLabelText('База'), 'shop')
    await user.type(within(dialog).getByLabelText('Пользователь'), 'verdict_ro')
    await user.type(within(dialog).getByLabelText('Пароль'), 'секрет')
    await user.click(within(dialog).getByRole('button', { name: 'Тест подключения' }))

    expect(await within(dialog).findByText('Соединение есть · 16.4')).toBeInTheDocument()
    expect(within(dialog).getByText('Права только на чтение')).toBeInTheDocument()
    expect(within(dialog).getByText('Схем: 1, таблиц: 2')).toBeInTheDocument()
    expect(
      within(dialog).getByText('shop.users.email: похоже на персональные данные'),
    ).toBeInTheDocument()

    const started = calls.find((call) => call.path.endsWith('/warehouse/checks'))
    expect(started?.body).toEqual({
      driver: 'postgres',
      host: 'db.example.com',
      port: null,
      database: 'shop',
      username: 'verdict_ro',
      secret: 'секрет',
      options: {},
    })
  })

  it('сохранение идёт по id пройденного теста, а не по полям формы', async () => {
    const calls = stubApi({
      ...WAREHOUSE_ROUTES,
      ...checkRoutes(PASSED_REPORT),
      'POST /api/v1/warehouse/connections': { status: 201, body: CONNECTION },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Добавить подключение' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Витрина')
    await user.type(within(dialog).getByLabelText('Хост'), 'db.example.com')
    await user.type(within(dialog).getByLabelText('База'), 'shop')
    await user.type(within(dialog).getByLabelText('Пользователь'), 'verdict_ro')
    await user.click(within(dialog).getByRole('button', { name: 'Тест подключения' }))
    await within(dialog).findByText('Соединение есть · 16.4')

    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))
    await waitFor(() =>
      expect(
        calls.find((call) => call.method === 'POST' && call.path.endsWith('/warehouse/connections'))
          ?.body,
      ).toEqual({
        name: 'Витрина',
        check_id: CHECK_ID,
      }),
    )
  })

  it('права на запись — сохранить нельзя, показана причина', async () => {
    stubApi({
      ...WAREHOUSE_ROUTES,
      ...checkRoutes({ ...PASSED_REPORT, read_only: false }),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Добавить подключение' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Витрина')
    await user.type(within(dialog).getByLabelText('Хост'), 'db.example.com')
    await user.type(within(dialog).getByLabelText('База'), 'shop')
    await user.type(within(dialog).getByLabelText('Пользователь'), 'verdict_ro')
    await user.click(within(dialog).getByRole('button', { name: 'Тест подключения' }))

    expect(
      await within(dialog).findByText('У пользователя есть права на запись — сохранить нельзя'),
    ).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })

  it('неудачный тест показывает причину от бэкенда', async () => {
    stubApi({
      ...WAREHOUSE_ROUTES,
      ...checkRoutes(
        {
          ok: false,
          read_only: false,
          server_version: '',
          schemas: 0,
          tables: 0,
          warnings: [],
          error: 'warehouse_auth_failed',
          catalog: [],
        },
        'failed',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Добавить подключение' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Витрина')
    await user.type(within(dialog).getByLabelText('Хост'), 'db.example.com')
    await user.type(within(dialog).getByLabelText('База'), 'shop')
    await user.type(within(dialog).getByLabelText('Пользователь'), 'verdict_ro')
    await user.click(within(dialog).getByRole('button', { name: 'Тест подключения' }))

    expect(await within(dialog).findByText('Соединение не удалось')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })

  it('видимые таблицы: отмеченные уходят списком целиком, колонки исключаются', async () => {
    const calls = stubApi({
      ...WAREHOUSE_ROUTES,
      [`PUT /api/v1/warehouse/connections/${CONNECTION.id}/tables`]: {
        status: 200,
        body: { tables: [] },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Видимые таблицы' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('checkbox', { name: 'shop.orders' })).toBeChecked()
    expect(within(dialog).getByRole('checkbox', { name: 'shop.users' })).not.toBeChecked()

    await user.click(within(dialog).getByRole('checkbox', { name: 'shop.users' }))
    await user.type(
      within(dialog).getAllByLabelText('Исключить колонки')[1] as HTMLElement,
      'email',
    )
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(
        calls.find((call) => call.method === 'PUT' && call.path.endsWith('/tables'))?.body,
      ).toEqual({
        tables: [
          { schema: 'shop', table: 'orders', excluded_columns: [] },
          { schema: 'shop', table: 'users', excluded_columns: ['email'] },
        ],
      }),
    )
  })

  it('лимиты компании редактируются и уходят целиком', async () => {
    const calls = stubApi({
      ...WAREHOUSE_ROUTES,
      'PUT /api/v1/warehouse/limits': { status: 200, body: { timeout_seconds: 30 } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    const timeout = await screen.findByLabelText('Таймаут запроса, секунд')
    await user.clear(timeout)
    await user.type(timeout, '30')
    await user.click(screen.getByRole('button', { name: 'Сохранить лимиты' }))

    await waitFor(() =>
      expect(
        (
          calls.find((call) => call.method === 'PUT' && call.path.endsWith('/limits'))?.body as
            Record<string, number> | undefined
        )?.timeout_seconds,
      ).toBe(30),
    )
  })

  it('объёмы правят в гигабайтах, а хранятся байты', async () => {
    const calls = stubApi({
      ...WAREHOUSE_ROUTES,
      'PUT /api/v1/warehouse/limits': { status: 200, body: { timeout_seconds: 30 } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    const scanned = await screen.findByLabelText('Максимум прочитанных данных, ГБ')
    expect(scanned).toHaveValue('20')
    await user.clear(scanned)
    await user.type(scanned, '1,5')
    await user.click(screen.getByRole('button', { name: 'Сохранить лимиты' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PUT')?.body).toMatchObject({
        max_scanned_bytes: 1.5 * 1024 ** 3,
      }),
    )
  })

  it('датасет BigQuery необязателен, и форма объясняет, зачем он', async () => {
    stubApi(WAREHOUSE_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Добавить подключение' }))
    const dialog = await screen.findByRole('dialog')
    await user.selectOptions(within(dialog).getByLabelText('Драйвер'), 'bigquery')

    expect(within(dialog).getByLabelText('ID проекта Google Cloud')).toBeInTheDocument()
    const dataset = within(dialog).getByLabelText('Датасет по умолчанию (необязательно)')
    expect(dataset).not.toBeRequired()
    expect(dataset).toHaveAccessibleDescription(/таблицы без датасета/)
  })

  it('продакт видит подключения и лимиты, но ничего не меняет', async () => {
    stubApi({
      ...WAREHOUSE_ROUTES,
      'GET /api/v1/auth/me': {
        status: 200,
        body: { ...ME, role: 'product', permissions: ['company.view'] },
      },
    })
    renderApp({ path: '/settings/connections' })

    expect(await screen.findByText('Витрина')).toBeInTheDocument()
    // Поля лимитов приходят отдельным запросом: дожидаемся их, иначе проверка пустая.
    expect(await screen.findByLabelText('Таймаут запроса, секунд')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Добавить подключение' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Видимые таблицы' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Сохранить лимиты' })).not.toBeInTheDocument()
  })

  it('отзыв доступа показывает ошибку бэкенда, если он не удался', async () => {
    stubApi({
      ...WAREHOUSE_ROUTES,
      [`POST /api/v1/warehouse/connections/${CONNECTION.id}/revoke`]: apiError(
        409,
        'connection_revoked',
        'Подключение уже отозвано.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/connections' })

    await user.click(await screen.findByRole('button', { name: 'Отозвать доступ' }))
    expect(await screen.findByText('Подключение уже отозвано.')).toBeInTheDocument()
  })
})
