import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ALL_SECTIONS, REAL_STAGE_3 } from '@/app/routes'
import { EMPTY_BOARD_ROUTES, ME, READY, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

/** Вошедший владелец: макет и меню живут за входом (этап 1). */
function signedIn() {
  // Канбан (S6) — стартовый экран, поэтому справочники доски нужны всем тестам
  // макета: без них экран падал бы на отсутствующей заглушке сети.
  return stubApi({ ...EMPTY_BOARD_ROUTES, 'GET /api/v1/auth/me': { status: 200, body: ME } })
}

describe('[stage0] макет и навигация', () => {
  it('корень ведёт на «Тесты» — стартовый экран', async () => {
    signedIn()
    const { router } = renderApp({ path: '/' })

    expect(await screen.findByRole('heading', { level: 1, name: 'Тесты' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/tests')
  })

  it('меню содержит все разделы screens-spec 0.1, активный отмечен', async () => {
    signedIn()
    renderApp({ path: '/settings/metrics' })

    const nav = await screen.findByRole('navigation', { name: 'Основное меню' })
    const links = within(nav).getAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual(
      ALL_SECTIONS.map((section) => section.path),
    )
    expect(within(nav).getByRole('link', { name: 'Каталог метрик' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  // Настоящие экраны: этапы 1 и 2 (S2, контекст компании, S3), каталог метрик и
  // библиотека запросов этапа 3 (S4, S5) — заглушки остались у разделов дальше.
  it.each(ALL_SECTIONS.filter((section) => section.stage > 2 && !REAL_STAGE_3.has(section.path)))(
    'раздел $path открывается и говорит, на каком этапе появится',
    async (section) => {
      signedIn()
      renderApp({ path: section.path })

      expect(
        await screen.findByText(`Экран появится на этапе ${section.stage}.`),
      ).toBeInTheDocument()
    },
  )

  it('переход по меню меняет экран', async () => {
    signedIn()
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('link', { name: 'История' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'История' })).toBeInTheDocument()
  })

  it('неизвестный адрес — страница «не найдено» со ссылкой к тестам', async () => {
    signedIn()
    renderApp({ path: '/nope' })

    expect(await screen.findByRole('heading', { name: 'Страница не найдена' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'К тестам' })).toHaveAttribute('href', '/tests')
  })
})

describe('[stage0] язык интерфейса', () => {
  it('переключение на EN меняет тексты, запоминается и ставит lang', async () => {
    stubApi({
      ...EMPTY_BOARD_ROUTES,
      'GET /api/v1/auth/me': { status: 200, body: ME },
      'PATCH /api/v1/auth/me': { status: 200, body: { ...ME, locale: 'en' } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('button', { name: 'en' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Tests' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Metric catalog' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'en' })).toHaveAttribute('aria-pressed', 'true')
    expect(localStorage.getItem('verdict.locale')).toBe('en')
    expect(document.documentElement.lang).toBe('en')
  })
})

describe('[stage0] состояние системы', () => {
  it('готовый бэкенд — «работает» и версия', async () => {
    signedIn()
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система работает'))
    expect(status).toHaveTextContent('v0.1.0')
  })

  it('503 от /ready — «недоступна»', async () => {
    stubApi(
      { 'GET /api/v1/auth/me': { status: 200, body: ME } },
      { ready: { status: 503, body: { ...READY, status: 'not_ready' } } },
    )
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система недоступна'))
  })

  it('бэкенд не отвечает — «недоступна», а не вечная проверка', async () => {
    stubApi({ 'GET /api/v1/auth/me': { status: 200, body: ME } }, { ready: 'network-error' })
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система недоступна'))
  })
})
