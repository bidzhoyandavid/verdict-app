import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { ALL_SECTIONS } from '@/app/routes'
import { renderApp, stubReady } from '@/test/render'

const READY = {
  status: 'ready',
  version: '0.1.0',
  checks: { database: { ok: true, reason: '' } },
}

describe('[stage0] макет и навигация', () => {
  it('корень ведёт на «Тесты» — стартовый экран', async () => {
    stubReady({ status: 200, body: READY })
    const { router } = renderApp({ path: '/' })

    expect(await screen.findByRole('heading', { level: 1, name: 'Тесты' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/tests')
  })

  it('меню содержит все разделы screens-spec 0.1, активный отмечен', async () => {
    stubReady({ status: 200, body: READY })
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

  it.each(ALL_SECTIONS)(
    'раздел $path открывается и говорит, на каком этапе появится',
    async (section) => {
      stubReady({ status: 200, body: READY })
      renderApp({ path: section.path })

      expect(
        await screen.findByText(`Экран появится на этапе ${section.stage}.`),
      ).toBeInTheDocument()
    },
  )

  it('переход по меню меняет экран', async () => {
    stubReady({ status: 200, body: READY })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('link', { name: 'История' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'История' })).toBeInTheDocument()
  })

  it('неизвестный адрес — страница «не найдено» со ссылкой к тестам', async () => {
    stubReady({ status: 200, body: READY })
    renderApp({ path: '/nope' })

    expect(await screen.findByRole('heading', { name: 'Страница не найдена' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'К тестам' })).toHaveAttribute('href', '/tests')
  })
})

describe('[stage0] язык интерфейса', () => {
  it('переключение на EN меняет тексты, запоминается и ставит lang', async () => {
    stubReady({ status: 200, body: READY })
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
    stubReady({ status: 200, body: READY })
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система работает'))
    expect(status).toHaveTextContent('v0.1.0')
  })

  it('503 от /ready — «недоступна»', async () => {
    stubReady({ status: 503, body: { ...READY, status: 'not_ready' } })
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система недоступна'))
  })

  it('бэкенд не отвечает — «недоступна», а не вечная проверка', async () => {
    stubReady('network-error')
    renderApp()

    const status = await screen.findByRole('status', { name: 'Состояние системы' })
    await waitFor(() => expect(status).toHaveTextContent('Система недоступна'))
  })
})
