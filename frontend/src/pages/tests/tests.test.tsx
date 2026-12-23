import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  apiError,
  board,
  DESIGN_ROUTES,
  IDEA_CARD,
  ME,
  METRIC,
  stubApi,
  stubEventSource,
  TEAM,
  TEST_CARD,
  TEST_DETAIL,
  TEST_ID,
  TEST_IN_DESIGN,
  TESTS_ROUTES,
} from '@/test/api'
import { renderApp } from '@/test/render'

describe('[stage4] канбан тестов (S6)', () => {
  it('показывает шесть колонок со счётчиками и карточки', async () => {
    stubApi(TESTS_ROUTES)
    renderApp({ path: '/tests' })

    expect(await screen.findByRole('heading', { level: 1, name: 'Тесты' })).toBeInTheDocument()
    const columns = screen.getAllByRole('region')
    expect(columns.map((column) => column.getAttribute('aria-label'))).toEqual([
      'Дизайн',
      'Проверка дизайна',
      'Разработка',
      'Идёт',
      'Анализ',
      'Решение',
    ])
    expect(screen.getByText('Дизайн · 1')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: TEST_CARD.name })).toBeInTheDocument()
    expect(screen.getByText('GR-001')).toBeInTheDocument()
    // Идеи — в своём разделе, а не на доске.
    expect(screen.queryByRole('link', { name: IDEA_CARD.name })).not.toBeInTheDocument()
  })

  // Этап 9: красит сервер (`overdue`) — ход за кем-то дольше двух рабочих дней.
  it('карточка без просроченного хода не тревожит цветом', async () => {
    stubApi(TESTS_ROUTES)
    renderApp({ path: '/tests' })

    expect(await screen.findByText('Ждёт 0 дней')).not.toHaveClass('text-destructive')
  })

  it('карточка ведёт на экран теста', async () => {
    stubApi(TESTS_ROUTES)
    renderApp({ path: '/tests' })

    expect(await screen.findByRole('link', { name: TEST_CARD.name })).toHaveAttribute(
      'href',
      `/tests/${TEST_ID}`,
    )
  })

  it('фильтры команды и «Мои» уходят в запрос доски', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      [`GET /api/v1/tests?team_id=${TEAM.id}`]: { status: 200, body: board() },
      [`GET /api/v1/tests?team_id=${TEAM.id}&mine=true`]: { status: 200, body: board() },
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.selectOptions(await screen.findByLabelText('Команда'), TEAM.id)
    await user.click(screen.getByLabelText('Мои'))

    await waitFor(() =>
      expect(calls.some((call) => call.path.endsWith(`team_id=${TEAM.id}&mine=true`))).toBe(true),
    )
  })

  it('пустая доска зовёт завести первый тест', async () => {
    stubApi({ ...TESTS_ROUTES, 'GET /api/v1/tests': { status: 200, body: board() } })
    renderApp({ path: '/tests' })

    expect(await screen.findByText(/Заведите первый/)).toBeInTheDocument()
  })

  it('идея в бэклог сохраняется по названию и ведёт на свой экран', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests/backlog': { status: 201, body: { ...TEST_DETAIL, id: TEST_ID } },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/backlog' })

    await user.click(await screen.findByRole('button', { name: '+ Идея в бэклог' }))
    await user.type(
      within(await screen.findByRole('dialog')).getByLabelText('Название'),
      'Онбординг',
    )
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${TEST_ID}`))
    const sent = calls.find((call) => call.path.endsWith('/tests/backlog'))
    expect(sent?.body).toEqual({ name: 'Онбординг', team_id: TEAM.id, change: '' })
  })

  it('кто не ведёт тесты, тот не видит кнопок создания', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/auth/me': {
        status: 200,
        body: { ...ME, role: 'viewer', permissions: ['company.view', 'tests.view'] },
      },
    })
    renderApp({ path: '/tests' })

    expect(await screen.findByRole('heading', { level: 1, name: 'Тесты' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '+ Новый тест' })).not.toBeInTheDocument()
  })
})

describe('[stage6] идущие тесты на доске', () => {
  it('показывает день теста, дату остановки и ждущее изменение плана', async () => {
    const running = {
      ...TEST_CARD,
      status: 'running',
      column: 'running',
      waiting_on: [],
      turn: 'pool',
      started_on: '2026-12-14',
      planned_stop: '2026-12-28',
      change_pending: true,
    }
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': { status: 200, body: board({ running: [running] }) },
    })
    renderApp({ path: '/tests' })

    const column = await screen.findByRole('region', { name: 'Идёт' })
    expect(within(column).getByRole('progressbar', { name: 'День 5 из 14' })).toHaveAttribute(
      'value',
      '5',
    )
    expect(within(column).getByText('Остановка: 28 декабря 2026 г.')).toBeInTheDocument()
    expect(within(column).getByText('Изменение плана ждёт решения')).toBeInTheDocument()
  })
})

async function fillForDesign(user: ReturnType<typeof userEvent.setup>) {
  await user.type(await screen.findByLabelText('Название'), 'Зелёная кнопка')
  await user.type(screen.getByLabelText('Что меняем'), 'Цвет кнопки')
  await user.type(screen.getByLabelText('Гипотеза своими словами'), 'Заказов больше')
  await user.selectOptions(screen.getByLabelText('Главная метрика'), METRIC.id)
}

describe('[stage4] форма теста (S7)', () => {
  it('«Сохранить в бэклог» создаёт идею и ведёт в бэклог', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests': { status: 201, body: TEST_DETAIL },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/tests/new/form' })

    await user.type(await screen.findByLabelText('Название'), 'Зелёная кнопка')
    await user.selectOptions(screen.getByLabelText('Главная метрика'), METRIC.id)
    await user.selectOptions(screen.getByLabelText('Платформа'), 'ios')
    await user.click(screen.getByRole('button', { name: 'Сохранить в бэклог' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/backlog'))
    const sent = calls.find((call) => call.method === 'POST' && call.path.endsWith('/tests'))
    expect(sent?.body).toMatchObject({
      name: 'Зелёная кнопка',
      team_id: TEAM.id,
      platform: 'ios',
      primary_metric_id: METRIC.id,
      planned_start: null,
    })
  })

  it('«Дальше» сохраняет и просит сервер перевести тест в дизайн', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests': { status: 201, body: TEST_DETAIL },
      [`POST /api/v1/tests/${TEST_ID}/design`]: { status: 200, body: TEST_DETAIL },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/tests/new/form' })

    await fillForDesign(user)
    await user.click(screen.getByRole('button', { name: 'Дальше: уточнения ассистента' }))

    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${TEST_ID}`))
    expect(calls.some((call) => call.path.endsWith(`/tests/${TEST_ID}/design`))).toBe(true)
  })

  it('«Дальше» с пустыми полями говорит у каждого, что заполнить, и ничего не создаёт', async () => {
    const calls = stubApi(TESTS_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/tests/new/form' })

    await user.type(await screen.findByLabelText('Название'), 'Зелёная кнопка')
    await user.click(screen.getByRole('button', { name: 'Дальше: уточнения ассистента' }))

    expect(await screen.findByText(/Опишите, что меняем/)).toBeInTheDocument()
    expect(screen.getByLabelText('Гипотеза своими словами')).toHaveAccessibleDescription(
      /Напишите гипотезу/,
    )
    expect(screen.getByLabelText('Главная метрика')).toHaveAccessibleDescription(/Выберите метрику/)
    expect(calls.some((call) => call.method === 'POST')).toBe(false)
  })

  it('перевод не удался — повтор правит созданный тест, а не заводит второй', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests': { status: 201, body: TEST_DETAIL },
      [`PATCH /api/v1/tests/${TEST_ID}`]: { status: 200, body: TEST_DETAIL },
      [`POST /api/v1/tests/${TEST_ID}/design`]: apiError(
        409,
        'test_busy',
        'Повторите через минуту.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests/new/form' })

    await fillForDesign(user)
    const next = screen.getByRole('button', { name: 'Дальше: уточнения ассистента' })
    await user.click(next)
    expect(await screen.findByText('Повторите через минуту.')).toBeInTheDocument()
    await user.click(next)

    await waitFor(() =>
      expect(calls.some((call) => call.method === 'PATCH' && call.path.endsWith(TEST_ID))).toBe(
        true,
      ),
    )
    expect(
      calls.filter((call) => call.method === 'POST' && call.path.endsWith('/tests')),
    ).toHaveLength(1)
  })

  it('форма теста в дизайне только сохраняет и возвращает к дизайну', async () => {
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`PATCH /api/v1/tests/${TEST_ID}`]: { status: 200, body: TEST_IN_DESIGN },
    })
    stubEventSource()
    const user = userEvent.setup()
    const { router } = renderApp({ path: `/tests/${TEST_ID}/form` })

    await user.click(await screen.findByRole('button', { name: 'Сохранить и вернуться к дизайну' }))

    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${TEST_ID}`))
    expect(calls.some((call) => call.path.endsWith('/design'))).toBe(false)
    expect(
      screen.queryByRole('button', { name: 'Дальше: уточнения ассистента' }),
    ).not.toBeInTheDocument()
  })

  it('отказ сервера показывается текстом, экран не меняется', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests': apiError(
        409,
        'test_form_incomplete',
        'Для дизайна нужна главная метрика.',
      ),
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/tests/new/form' })

    await user.type(await screen.findByLabelText('Название'), 'Зелёная кнопка')
    await user.click(screen.getByRole('button', { name: 'Сохранить в бэклог' }))

    expect(await screen.findByText('Для дизайна нужна главная метрика.')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/tests/new/form')
  })

  it('форма заведённого теста открывается заполненной', async () => {
    stubApi(TESTS_ROUTES)
    renderApp({ path: `/tests/${TEST_ID}/form` })

    await waitFor(() => expect(screen.getByLabelText('Название')).toHaveValue(TEST_DETAIL.name))
    expect(screen.getByLabelText('Что меняем')).toHaveValue(TEST_DETAIL.change)
    expect(screen.getByLabelText('Платформа')).toHaveValue('ios')
    expect(screen.getByLabelText('Главная метрика')).toHaveValue(METRIC.id)
  })

  it('чужой тест открывается только на чтение', async () => {
    stubApi({
      ...TESTS_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}`]: { status: 200, body: { ...TEST_DETAIL, can_edit: false } },
    })
    renderApp({ path: `/tests/${TEST_ID}/form` })

    expect(await screen.findByText(/можете только смотреть/)).toBeInTheDocument()
    expect(screen.getByLabelText('Название')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Сохранить в бэклог' })).not.toBeInTheDocument()
  })

  it('нужной метрики нет — ссылка ведёт в каталог', async () => {
    stubApi(TESTS_ROUTES)
    renderApp({ path: '/tests/new/form' })

    expect(await screen.findByRole('link', { name: /Нужной метрики нет/ })).toHaveAttribute(
      'href',
      '/settings/metrics',
    )
  })
})
