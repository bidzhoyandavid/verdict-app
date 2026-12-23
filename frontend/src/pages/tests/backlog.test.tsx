import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ANALYST_ID,
  apiError,
  board,
  DESIGN_ROUTES,
  IDEA_CARD,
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

const IDEA = {
  ...TEST_DETAIL,
  ...IDEA_CARD,
  change: 'Переписать онбординг',
  hypothesis: '',
  missing_form: ['hypothesis', 'primary_metric_id'],
}
const REJECTED = {
  ...IDEA_CARD,
  id: 'eeeeeeee-eeee-7eee-8eee-eeeeeeeeeeee',
  name: 'Тёмная тема',
  rejected_at: '2026-12-20T10:00:00Z',
  rejected_reason: 'Мало трафика',
}
const IDEA_PATH = `/api/v1/tests/${IDEA_CARD.id}`
const ideaRoutes = (detail: unknown = IDEA) => ({
  ...TESTS_ROUTES,
  [`GET ${IDEA_PATH}`]: { status: 200, body: detail },
  [`GET ${IDEA_PATH}/messages`]: {
    status: 200,
    body: { messages: [], pending_question: null, tokens_used: 0 },
  },
})

describe('[stage9] бэклог', () => {
  it('открывается из меню и делит идеи на «В работе» и «Отклонённые»', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': {
        status: 200,
        body: board({ backlog: [IDEA_CARD, REJECTED], design: [TEST_CARD] }),
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests' })

    await user.click(await screen.findByRole('link', { name: 'Бэклог' }))
    const list = await screen.findByRole('list', { name: 'Бэклог' })
    expect(within(list).getByRole('link', { name: IDEA_CARD.name })).toHaveAttribute(
      'href',
      `/tests/${IDEA_CARD.id}`,
    )
    expect(within(list).queryByText(TEST_CARD.name)).not.toBeInTheDocument()
    expect(within(list).queryByText(REJECTED.name)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Отклонённые · 1' }))
    expect(await screen.findByRole('link', { name: REJECTED.name })).toBeInTheDocument()
    expect(screen.getByText('Мало трафика')).toBeInTheDocument()
  })

  it('на экране идеи — чат с ассистентом и перевод в тест', async () => {
    stubEventSource()
    const calls = stubApi({
      ...ideaRoutes(),
      [`POST ${IDEA_PATH}/design`]: { status: 200, body: {} },
    })
    const user = userEvent.setup()
    renderApp({ path: `/tests/${IDEA_CARD.id}` })

    expect(await screen.findByText(/стоит ли её проверять тестом/)).toBeInTheDocument()
    expect(screen.getByLabelText('Сообщение ассистенту')).toBeInTheDocument()
    expect(screen.getByText('Переписать онбординг')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Сделать тестом' }))
    await waitFor(() => expect(calls.some((call) => call.path.endsWith('/design'))).toBe(true))
  })

  it('отклонить можно только с причиной', async () => {
    stubEventSource()
    const calls = stubApi({
      ...ideaRoutes(),
      [`POST ${IDEA_PATH}/reject`]: { status: 200, body: {} },
    })
    const user = userEvent.setup()
    renderApp({ path: `/tests/${IDEA_CARD.id}` })

    await user.click(await screen.findByRole('button', { name: 'Отклонить' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Отклонить' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText('Причина'), 'Мало трафика')
    await user.click(within(dialog).getByRole('button', { name: 'Отклонить' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(calls.find((call) => call.path.endsWith('/reject'))?.body).toEqual({
      reason: 'Мало трафика',
    })
  })

  it('отклонённую идею возвращают в бэклог; чат до этого закрыт', async () => {
    stubEventSource()
    const calls = stubApi({
      ...ideaRoutes({ ...IDEA, ...REJECTED, id: IDEA_CARD.id, can_edit: false }),
      [`POST ${IDEA_PATH}/restore`]: { status: 200, body: {} },
    })
    const user = userEvent.setup()
    renderApp({ path: `/tests/${IDEA_CARD.id}` })

    expect(await screen.findByText('Мало трафика')).toBeInTheDocument()
    expect(screen.queryByLabelText('Сообщение ассистенту')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Сделать тестом' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Вернуть в бэклог' }))
    await waitFor(() => expect(calls.some((call) => call.path.endsWith('/restore'))).toBe(true))
  })

  it('чужую идею только смотрят', async () => {
    stubEventSource()
    stubApi(ideaRoutes({ ...IDEA, author_id: ANALYST_ID, can_edit: false }))
    renderApp({ path: `/tests/${IDEA_CARD.id}` })

    expect(await screen.findByText(/можете только смотреть/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Отклонить' })).not.toBeInTheDocument()
  })
})

describe('[stage9] новый тест начинается с разговора', () => {
  it('рассказ уходит ассистенту и открывает экран теста', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      'POST /api/v1/tests/start': { status: 201, body: { id: TEST_ID } },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: '/tests/new' })

    // Полей формы здесь нет: про метрику спросит ассистент.
    expect(await screen.findByLabelText('Что хотите проверить?')).toBeInTheDocument()
    expect(screen.queryByLabelText('Главная метрика')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Команда')).toHaveValue(TEAM.id))
    await user.type(screen.getByLabelText('Что хотите проверить?'), 'Хотим зелёную кнопку')
    await user.click(screen.getByRole('button', { name: 'Обсудить с ассистентом' }))

    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${TEST_ID}`))
    expect(calls.find((call) => call.path.endsWith('/tests/start'))?.body).toEqual({
      team_id: TEAM.id,
      text: 'Хотим зелёную кнопку',
    })
  })

  it('отказ сервера не теряет рассказ; форма руками — по ссылке', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'POST /api/v1/tests/start': apiError(404, 'team_not_found', 'Команда не найдена.'),
    })
    const user = userEvent.setup()
    renderApp({ path: '/tests/new' })

    const story = await screen.findByLabelText('Что хотите проверить?')
    await user.type(story, 'Идея')
    await user.click(screen.getByRole('button', { name: 'Обсудить с ассистентом' }))
    expect(await screen.findByText('Команда не найдена.')).toBeInTheDocument()
    expect(story).toHaveValue('Идея')
    expect(screen.getByRole('link', { name: 'Заполнить форму вручную' })).toHaveAttribute(
      'href',
      '/tests/new/form',
    )
  })

  it('без команд говорит, где их завести', async () => {
    stubApi({ ...TESTS_ROUTES, 'GET /api/v1/teams': { status: 200, body: { teams: [] } } })
    renderApp({ path: '/tests/new' })
    expect(await screen.findByText(/Сначала нужна команда/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Обсудить с ассистентом' })).toBeDisabled()
  })

  it('дизайн показывает номер, что понял ассистент, и прячет его служебные реплики', async () => {
    stubEventSource()
    const message = {
      role: 'assistant',
      author_id: null,
      created_at: '2026-12-23T10:00:00Z',
    }
    stubApi({
      ...DESIGN_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}`]: {
        status: 200,
        body: { ...TEST_IN_DESIGN, hypothesis: '', missing_form: ['hypothesis'] },
      },
      [`GET /api/v1/tests/${TEST_ID}/messages`]: {
        status: 200,
        body: {
          messages: [
            {
              ...message,
              id: 'work',
              text: 'Сейчас посмотрю каталог',
              context: { tool_calls: [{ id: 'a', name: 'search_metrics', input: {} }] },
            },
            { ...message, id: 'ask', text: 'Для кого это?', context: { kind: 'question' } },
          ],
          pending_question: null,
          tokens_used: 10,
        },
      },
    })
    renderApp({ path: `/tests/${TEST_ID}` })

    expect(await screen.findByText('Для кого это?')).toBeInTheDocument()
    expect(screen.queryByText('Сейчас посмотрю каталог')).not.toBeInTheDocument()
    expect(screen.getByText('GR-001')).toBeInTheDocument()
    const facts = screen.getByLabelText('О чём тест')
    expect(within(facts).getByText(TEST_DETAIL.change)).toBeInTheDocument()
    expect(within(facts).getByText('Пока не ясно')).toBeInTheDocument()
    expect(screen.getByText('1. Разговор')).toHaveAttribute('aria-current', 'step')
  })

  it('ответ пришёл вместе с первой загрузкой чата — план всё равно перечитывается', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}/messages`]: {
        status: 200,
        body: {
          messages: [
            {
              id: 'tool',
              role: 'tool',
              text: '{}',
              context: {},
              author_id: null,
              created_at: '2026-12-23T10:00:00Z',
            },
          ],
          pending_question: null,
          tokens_used: 10,
        },
      },
    })
    renderApp({ path: `/tests/${TEST_ID}` })

    await waitFor(() =>
      expect(calls.filter((call) => call.path.endsWith(`/tests/${TEST_ID}`)).length).toBe(2),
    )
  })
})
