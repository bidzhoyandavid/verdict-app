import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ANALYST_ID,
  apiError,
  CHAT_QUESTION,
  CHAT_REPLY,
  DESIGN_ROUTES,
  OVERLAP,
  SIMILAR,
  stubApi,
  stubEventSource,
  TEST_DETAIL,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

const PATH = `/tests/${TEST_ID}`

describe('[stage4] дизайн теста (S8): план и предрасчёт', () => {
  it('показывает поля плана, версию и числа предрасчёта', async () => {
    stubEventSource()
    stubApi(DESIGN_ROUTES)
    renderApp({ path: PATH })

    expect(
      await screen.findByRole('heading', { level: 1, name: TEST_DETAIL.name }),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Единица рандомизации')).toHaveValue('user')
    expect(screen.getByLabelText('Базовое значение')).toHaveValue(0.12)
    expect(screen.getByText('Версии: 2')).toBeInTheDocument()

    const estimate = screen.getByLabelText('Предрасчёт')
    expect(within(estimate).getByText('22000')).toBeInTheDocument()
    expect(within(estimate).getByText('5')).toBeInTheDocument()
  })

  it('без базового значения и эффекта предрасчёта нет, а не выдуманные числа', async () => {
    stubEventSource()
    stubApi({
      ...DESIGN_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}`]: {
        status: 200,
        body: { ...TEST_IN_DESIGN, plan: { ...TEST_IN_DESIGN.plan, estimate: {} } },
      },
    })
    renderApp({ path: PATH })

    expect(await screen.findByText(/Предрасчёта нет/)).toBeInTheDocument()
  })

  it('экран говорит, каких ответов ассистенту ещё не хватает', async () => {
    stubEventSource()
    stubApi(DESIGN_ROUTES)
    renderApp({ path: PATH })

    expect(await screen.findByText(/Ограничители, Исключения, Число вариантов/)).toBeInTheDocument()
  })

  it('правка делит поля на ответы и поля плана и просит пересчёт', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`PATCH /api/v1/tests/${TEST_ID}/plan`]: { status: 200, body: TEST_IN_DESIGN },
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    await user.type(await screen.findByLabelText('Число вариантов'), '3')
    await user.type(screen.getByLabelText('Критерий решения'), 'Растёт конверсия')
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))

    await waitFor(() => expect(calls.some((call) => call.method === 'PATCH')).toBe(true))
    const sent = calls.find((call) => call.method === 'PATCH')
    expect(sent?.body).toEqual({
      fields: { decision_rule: 'Растёт конверсия' },
      answers: { variants: 3 },
      recompute: true,
    })
  })

  it('отказ сервера по полю плана показывается текстом', async () => {
    stubEventSource()
    stubApi({
      ...DESIGN_ROUTES,
      [`PATCH /api/v1/tests/${TEST_ID}/plan`]: apiError(
        409,
        'plan_field_invalid',
        'Поле плана не распознано.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    await user.type(await screen.findByLabelText('Число вариантов'), '3')
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))

    expect(await screen.findByText('Поле плана не распознано.')).toBeInTheDocument()
  })

  it('чужой тест открывается только на чтение', async () => {
    stubEventSource()
    stubApi({
      ...DESIGN_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}`]: {
        status: 200,
        body: { ...TEST_IN_DESIGN, can_edit: false, author_id: ANALYST_ID },
      },
    })
    renderApp({ path: PATH })

    expect(await screen.findByText(/можете только смотреть/)).toBeInTheDocument()
    expect(screen.getByLabelText('Базовое значение')).toBeDisabled()
    expect(
      screen.queryByRole('button', { name: 'Сохранить и пересчитать' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Сообщение ассистенту')).not.toBeInTheDocument()
  })
})

describe('[stage4] дизайн теста (S8): подсказки и возврат', () => {
  it('показывает пересечения с идущими тестами и похожие прошлые', async () => {
    stubEventSource()
    stubApi(DESIGN_ROUTES)
    renderApp({ path: PATH })

    expect(await screen.findByRole('link', { name: OVERLAP.name })).toHaveAttribute(
      'href',
      `/tests/${OVERLAP.test_id}`,
    )
    expect(screen.getByText(/та же метрика, та же команда/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: SIMILAR.name })).toBeInTheDocument()
    expect(screen.getByText(/Ожидаемый эффект: 0.05/)).toBeInTheDocument()
  })

  it('«Вернуть в бэклог» просит сервер и уводит в бэклог', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`POST /api/v1/tests/${TEST_ID}/backlog`]: { status: 200, body: TEST_DETAIL },
    })
    const user = userEvent.setup()
    const { router } = renderApp({ path: PATH })

    await user.click(await screen.findByRole('button', { name: 'Вернуть в бэклог' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/backlog'))
    expect(calls.some((call) => call.path.endsWith(`/tests/${TEST_ID}/backlog`))).toBe(true)
  })
})

describe('[stage4] дизайн теста (S8): чат с ассистентом', () => {
  it('показывает переписку, израсходованные токены и ожидание ответа', async () => {
    stubEventSource()
    stubApi(DESIGN_ROUTES)
    renderApp({ path: PATH })

    expect(await screen.findByText(CHAT_REPLY.text)).toBeInTheDocument()
    expect(screen.getByText(CHAT_QUESTION.text)).toBeInTheDocument()
    expect(screen.getByText('Токенов: 1200')).toBeInTheDocument()
    expect(screen.getByText('Ассистент ждёт ответа на свой вопрос.')).toBeInTheDocument()
  })

  it('реплика уходит в API, а поле очищается', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`POST /api/v1/tests/${TEST_ID}/messages`]: { status: 201, body: CHAT_REPLY },
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    const input = await screen.findByLabelText('Сообщение ассистенту')
    await user.type(input, 'Рандомизируем по пользователю')
    await user.click(screen.getByRole('button', { name: 'Отправить' }))

    await waitFor(() => expect(input).toHaveValue(''))
    const sent = calls.find((call) => call.method === 'POST')
    expect(sent?.body).toEqual({ text: 'Рандомизируем по пользователю' })
  })

  it('ответ ассистента приходит потоком и появляется в переписке', async () => {
    const source = stubEventSource()
    stubApi(DESIGN_ROUTES)
    renderApp({ path: PATH })

    await screen.findByText(CHAT_REPLY.text)
    await waitFor(() => expect(source.last).not.toBeNull())
    // Поток продолжается с последнего показанного сообщения, а не с начала.
    expect(source.last?.url).toBe(`/api/v1/tests/${TEST_ID}/stream?after=${CHAT_QUESTION.id}`)

    source.last?.emit({
      id: '77777777-7777-7777-8777-777777777777',
      role: 'assistant',
      text: 'Понял: рандомизация по пользователю.',
      context: {},
      author_id: null,
      created_at: '2026-12-18T10:01:00Z',
    })

    expect(await screen.findByText('Понял: рандомизация по пользователю.')).toBeInTheDocument()
  })
})

describe('[stage9] чат дизайна: разметка, ожидание, отправка', () => {
  function chatRoutes(messages: unknown[]) {
    return {
      ...DESIGN_ROUTES,
      [`GET /api/v1/tests/${TEST_ID}/messages`]: {
        status: 200,
        body: { messages, pending_question: null, tokens_used: 0 },
      },
    }
  }
  const now = () => new Date().toISOString()

  it('разметка ответа отображается, ссылки и картинки — нет', async () => {
    stubEventSource()
    const text =
      '**Суть:** идея ясна\n\n- [сайт](https://example.test)\n- ![x](https://example.test/a.png)'
    stubApi(chatRoutes([{ ...CHAT_QUESTION, context: {}, text }]))
    renderApp({ path: PATH })

    expect((await screen.findByText('Суть:')).tagName).toBe('STRONG')
    expect(screen.queryByRole('link', { name: 'сайт' })).not.toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull()
  })

  it('пока ход за ассистентом, видно, что он думает', async () => {
    stubEventSource()
    stubApi(chatRoutes([{ ...CHAT_REPLY, created_at: now() }]))
    renderApp({ path: PATH })

    expect(await screen.findByText(/Ассистент думает/)).toBeInTheDocument()
  })

  it('шаг оборвался — экран просит отправить ещё раз, а не ждёт вечно', async () => {
    stubEventSource()
    stubApi(chatRoutes([CHAT_REPLY]))
    renderApp({ path: PATH })

    expect(await screen.findByText(/Ассистент не ответил/)).toBeInTheDocument()
    expect(screen.queryByText(/Ассистент думает/)).not.toBeInTheDocument()
  })

  it('Ctrl+Enter отправляет сообщение', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`POST /api/v1/tests/${TEST_ID}/messages`]: { status: 202, body: CHAT_REPLY },
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    await user.type(await screen.findByLabelText('Сообщение ассистенту'), 'По пользователям')
    await user.keyboard('{Control>}{Enter}{/Control}')

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'POST')?.body).toMatchObject({
        text: 'По пользователям',
      }),
    )
  })
})
