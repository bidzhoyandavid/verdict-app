import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { apiError, EMPTY_BOARD_ROUTES, ME, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const signedIn = { 'GET /api/v1/auth/me': { status: 200, body: ME } }

describe('[stage1] профиль', () => {
  it('показывает, кто вошёл, и сохраняет имя и язык', async () => {
    const calls = stubApi({
      ...signedIn,
      'PATCH /api/v1/auth/me': { status: 200, body: { ...ME, name: 'Анна Б.', locale: 'en' } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/profile' })

    const page = within(await screen.findByRole('main'))
    expect(page.getByText('owner@example.com')).toBeInTheDocument()
    expect(page.getByText('Владелец')).toBeInTheDocument()

    await user.clear(screen.getByLabelText('Имя'))
    await user.type(screen.getByLabelText('Имя'), 'Анна Б.')
    await user.selectOptions(screen.getByLabelText('Язык'), 'en')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
        name: 'Анна Б.',
        locale: 'en',
      }),
    )
    // Язык профиля применяется к интерфейсу (A7).
    expect(await screen.findByRole('heading', { level: 1, name: 'Profile' })).toBeInTheDocument()
  })

  it('смена пароля: текущий и новый уходят на сервер, поля очищаются', async () => {
    const calls = stubApi({ ...signedIn, 'POST /api/v1/auth/password/change': { status: 204 } })
    const user = userEvent.setup()
    renderApp({ path: '/profile' })

    await user.type(await screen.findByLabelText('Текущий пароль'), 'plain test words 42')
    await user.type(screen.getByLabelText('Новый пароль'), 'another plain words 7')
    await user.click(screen.getByRole('button', { name: 'Сменить пароль' }))

    expect(await screen.findByText(/Пароль изменён/)).toBeInTheDocument()
    expect(calls.find((call) => call.path.endsWith('/password/change'))?.body).toEqual({
      current_password: 'plain test words 42',
      new_password: 'another plain words 7',
    })
    expect(screen.getByLabelText('Текущий пароль')).toHaveValue('')
  })

  it('неверный текущий пароль — сообщение бэкенда', async () => {
    stubApi({
      ...signedIn,
      'POST /api/v1/auth/password/change': apiError(
        400,
        'wrong_current_password',
        'Текущий пароль неверен.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/profile' })

    await user.type(await screen.findByLabelText('Текущий пароль'), 'plain test words 42')
    await user.type(screen.getByLabelText('Новый пароль'), 'another plain words 7')
    await user.click(screen.getByRole('button', { name: 'Сменить пароль' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Текущий пароль неверен.')
  })
})

describe('[stage1] выход', () => {
  it('«Выйти» закрывает сессию и возвращает на форму входа', async () => {
    // После выхода сервер отвечает 401, как в жизни: иначе экран входа тут же
    // вернул бы вошедшего обратно.
    let session = true
    const calls = stubApi({
      'GET /api/v1/auth/me': () =>
        session
          ? { status: 200, body: ME }
          : { status: 401, body: { code: 'unauthorized', message: 'Нужно войти.' } },
      'POST /api/v1/auth/logout': () => {
        session = false
        return { status: 204 }
      },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('button', { name: 'Выйти' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(calls.some((call) => call.path.endsWith('/auth/logout'))).toBe(true)
  })

  it('«Выйти везде» бьёт по другому эндпоинту', async () => {
    const calls = stubApi({ ...signedIn, 'POST /api/v1/auth/logout-all': { status: 204 } })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('button', { name: 'Выйти везде' }))

    await waitFor(() =>
      expect(calls.some((call) => call.path.endsWith('/auth/logout-all'))).toBe(true),
    )
  })
})

describe('[stage1] язык из профиля', () => {
  it('интерфейс открывается на языке вошедшего, а не на языке браузера', async () => {
    stubApi({
      ...EMPTY_BOARD_ROUTES,
      'GET /api/v1/auth/me': { status: 200, body: { ...ME, locale: 'en' } },
    })
    renderApp({ path: '/tests', locale: 'ru' })

    expect(await screen.findByRole('heading', { level: 1, name: 'Tests' })).toBeInTheDocument()
    await waitFor(() => expect(document.documentElement.lang).toBe('en'))
  })
})
