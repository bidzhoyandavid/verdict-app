import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { apiError, ME, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const PASSWORD = 'plain test words 42'

async function fill(label: string, value: string) {
  const user = userEvent.setup()
  await user.clear(screen.getByLabelText(label))
  await user.type(screen.getByLabelText(label), value)
}

describe('[stage1] вход (S1)', () => {
  it('почта и пароль пускают внутрь и ведут на стартовый экран', async () => {
    // /me без заглушки — 401: человек ещё не вошёл.
    const calls = stubApi({ 'POST /api/v1/auth/login': { status: 200, body: ME } })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/login' })

    await fill('Почта', 'owner@example.com')
    await fill('Пароль', PASSWORD)
    await user.click(screen.getByRole('button', { name: 'Войти' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    const login = calls.find((call) => call.path === '/api/v1/auth/login')
    expect(login?.body).toEqual({ email: 'owner@example.com', password: PASSWORD })
  })

  it('неверный пароль — сообщение бэкенда, человек остаётся на форме', async () => {
    stubApi({
      'POST /api/v1/auth/login': apiError(401, 'invalid_credentials', 'Неверная почта или пароль.'),
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/login' })

    await fill('Почта', 'owner@example.com')
    await fill('Пароль', 'wrong')
    await user.click(screen.getByRole('button', { name: 'Войти' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Неверная почта или пароль.')
    expect(router.state.location.pathname).toBe('/login')
  })

  it('блокировка после серии неудач показывается как есть', async () => {
    stubApi({
      'POST /api/v1/auth/login': apiError(
        429,
        'login_locked',
        'Слишком много неудачных попыток. Попробуйте через 15 минут.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/login' })

    await fill('Почта', 'owner@example.com')
    await fill('Пароль', 'wrong')
    await user.click(screen.getByRole('button', { name: 'Войти' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Попробуйте через 15 минут')
  })

  it('язык интерфейса уходит в заголовке запроса — ошибки приходят на нём', async () => {
    const calls = stubApi({
      'POST /api/v1/auth/login': apiError(
        401,
        'invalid_credentials',
        'Incorrect email or password.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/login', locale: 'en' })

    await user.type(screen.getByLabelText('Email'), 'owner@example.com')
    await user.type(screen.getByLabelText('Password'), 'wrong')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    await screen.findByRole('alert')
    const login = calls.find((call) => call.path === '/api/v1/auth/login')
    expect(login?.headers['accept-language']).toBe('en')
  })
})

describe('[stage1] доступ к экранам', () => {
  it('невошедшего уводит на вход и возвращает туда, куда он шёл', async () => {
    stubApi({ 'POST /api/v1/auth/login': { status: 200, body: ME } })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/settings/members' })

    expect(await screen.findByRole('heading', { name: 'Вход' })).toBeInTheDocument()

    await fill('Почта', 'owner@example.com')
    await fill('Пароль', PASSWORD)
    await user.click(screen.getByRole('button', { name: 'Войти' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/members'))
  })

  it('вошедшему форма входа не показывается', async () => {
    stubApi({ 'GET /api/v1/auth/me': { status: 200, body: ME } })
    const { router } = renderApp({ path: '/login' })

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
  })
})

describe('[stage1] приглашение (S1b)', () => {
  const invite = {
    email: 'anna@example.com',
    name: '',
    role: 'analyst',
    locale: 'ru',
    company_name: 'Acme',
    inviter_name: 'Борис',
    team_names: ['Growth'],
    expires_at: '2026-12-31T00:00:00Z',
  }

  it('показывает, кто и куда зовёт, и создаёт аккаунт', async () => {
    const calls = stubApi({
      'POST /api/v1/auth/invite/lookup': { status: 200, body: invite },
      'POST /api/v1/auth/invite/accept': { status: 200, body: ME },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/invite', hash: '#token=invite-token' })

    expect(await screen.findByText(/Борис приглашает вас/)).toBeInTheDocument()
    expect(screen.getByText('Growth')).toBeInTheDocument()
    expect(screen.getByText('Аналитик')).toBeInTheDocument()

    await fill('Имя', 'Анна')
    await fill('Новый пароль', PASSWORD)
    await fill('Повторите пароль', PASSWORD)
    await user.click(screen.getByRole('button', { name: 'Создать аккаунт и войти' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    const accept = calls.find((call) => call.path === '/api/v1/auth/invite/accept')
    expect(accept?.body).toEqual({
      token: 'invite-token',
      name: 'Анна',
      password: PASSWORD,
      locale: 'ru',
    })
  })

  it('разные пароли не отправляются на сервер', async () => {
    const calls = stubApi({ 'POST /api/v1/auth/invite/lookup': { status: 200, body: invite } })
    const user = userEvent.setup()
    renderApp({ path: '/invite', hash: '#token=invite-token' })

    await screen.findByText(/Борис приглашает вас/)
    await fill('Имя', 'Анна')
    await fill('Новый пароль', PASSWORD)
    await fill('Повторите пароль', 'another words 11')
    await user.click(screen.getByRole('button', { name: 'Создать аккаунт и войти' }))

    expect(await screen.findByText('Пароли не совпадают.')).toBeInTheDocument()
    expect(calls.some((call) => call.path === '/api/v1/auth/invite/accept')).toBe(false)
  })

  it('просроченная ссылка — просьба попросить новое приглашение', async () => {
    stubApi({
      'POST /api/v1/auth/invite/lookup': apiError(
        410,
        'link_expired',
        'Срок ссылки истёк. Попросите владельца отправить приглашение повторно.',
      ),
    })
    renderApp({ path: '/invite', hash: '#token=old' })

    expect(await screen.findByRole('alert')).toHaveTextContent('Срок ссылки истёк')
    expect(screen.getByRole('link', { name: 'Вернуться ко входу' })).toBeInTheDocument()
  })

  it('ссылка без токена не отправляет запрос', async () => {
    const calls = stubApi({})
    renderApp({ path: '/invite' })

    expect(await screen.findByRole('alert')).toHaveTextContent('Ссылка неполная')
    expect(calls.some((call) => call.path.includes('invite'))).toBe(false)
  })
})

describe('[stage1] пароль', () => {
  it('«забыли пароль» отвечает одинаково, не раскрывая почту', async () => {
    const calls = stubApi({ 'POST /api/v1/auth/password/forgot': { status: 202 } })
    const user = userEvent.setup()
    renderApp({ path: '/forgot-password' })

    await fill('Почта', 'nobody@example.com')
    await user.click(screen.getByRole('button', { name: 'Прислать ссылку' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Если такая почта есть в Verdict')
    expect(calls.find((call) => call.path.endsWith('/password/forgot'))?.body).toEqual({
      email: 'nobody@example.com',
    })
  })

  it('сброс пароля по ссылке из письма сразу пускает внутрь', async () => {
    const calls = stubApi({ 'POST /api/v1/auth/password/reset': { status: 200, body: ME } })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/reset-password', hash: '#token=reset-token' })

    await fill('Новый пароль', PASSWORD)
    await fill('Повторите пароль', PASSWORD)
    await user.click(screen.getByRole('button', { name: 'Сохранить и войти' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/tests'))
    expect(calls.find((call) => call.path.endsWith('/password/reset'))?.body).toEqual({
      token: 'reset-token',
      password: PASSWORD,
    })
  })

  it('короткий пароль не уходит на сервер', async () => {
    const calls = stubApi({})
    const user = userEvent.setup()
    renderApp({ path: '/reset-password', hash: '#token=reset-token' })

    await fill('Новый пароль', 'short')
    await fill('Повторите пароль', 'short')
    await user.click(screen.getByRole('button', { name: 'Сохранить и войти' }))

    await waitFor(() =>
      expect(screen.getByLabelText('Новый пароль')).toHaveAttribute('aria-invalid', 'true'),
    )
    expect(calls.some((call) => call.path.endsWith('/password/reset'))).toBe(false)
  })
})
