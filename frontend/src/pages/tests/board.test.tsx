import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ANALYST_ID, board, IDEA_CARD, ME, stubApi, TEST_CARD, TESTS_ROUTES } from '@/test/api'
import { renderApp } from '@/test/render'

describe('[stage9] канбан (S6)', () => {
  it('анализ ведут автор и аналитик — карточка называет обоих, а не «любого»', async () => {
    const analysis = { ...TEST_CARD, status: 'analysis', column: 'analysis' }
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': {
        status: 200,
        body: board({
          analysis: [
            {
              ...analysis,
              id: 'both',
              name: 'Анализ идёт',
              waiting_on: [ME.id, ANALYST_ID],
              turn: 'author_and_signers',
            },
            {
              ...analysis,
              id: 'review',
              name: 'Вывод на проверке',
              status: 'conclusion_review',
              waiting_on: [ANALYST_ID],
              turn: 'signers',
            },
          ],
        }),
      },
    })
    renderApp({ path: '/tests' })

    expect(await screen.findByText('Сейчас у: вас, Борис')).toBeInTheDocument()
    expect(screen.getByText('Сейчас у: Борис')).toBeInTheDocument()
    expect(screen.queryByText('Сейчас у: любой аналитик команды')).not.toBeInTheDocument()
  })

  it('красная карточка — когда ход за кем-то дольше двух рабочих дней', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': {
        status: 200,
        body: board({
          design_review: [
            {
              ...TEST_CARD,
              status: 'design_review',
              column: 'design_review',
              waiting_days: 3,
              overdue: true,
            },
          ],
        }),
      },
    })
    renderApp({ path: '/tests' })
    expect(await screen.findByText('Ждёт 3 дня')).toHaveClass('text-destructive')
  })

  it('свою идею тащат из «Бэклога» в «Дизайн»; без полной формы — в форму', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': { status: 200, body: board({ backlog: [IDEA_CARD] }) },
      [`POST /api/v1/tests/${IDEA_CARD.id}/design`]: {
        status: 409,
        body: { code: 'test_form_incomplete', message: 'Заполните форму' },
      },
    })
    const { router } = renderApp({ path: '/tests' })

    const card = (await screen.findByRole('link', { name: IDEA_CARD.name })).closest(
      '[draggable="true"]',
    )
    expect(card).not.toBeNull()
    const design = screen.getByRole('region', { name: 'Дизайн' })
    fireEvent.dragStart(card!)
    fireEvent.dragOver(design)
    fireEvent.drop(design)

    await waitFor(() =>
      expect(calls.some((call) => call.method === 'POST' && call.path.endsWith('/design'))).toBe(
        true,
      ),
    )
    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${IDEA_CARD.id}/form`))
  })

  it('чужую идею и тест не по статусу не тащат', async () => {
    stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': {
        status: 200,
        body: board({ backlog: [{ ...IDEA_CARD, author_id: ANALYST_ID }], design: [TEST_CARD] }),
      },
    })
    renderApp({ path: '/tests' })
    const backlog = await screen.findByRole('region', { name: 'Бэклог' })
    await within(backlog).findByRole('link', { name: IDEA_CARD.name })
    expect(document.querySelector('[draggable="true"]')).toBeNull()
  })

  it('с клавиатуры — кнопка «В дизайн»: форма полная — открывается дизайн', async () => {
    const calls = stubApi({
      ...TESTS_ROUTES,
      'GET /api/v1/tests': { status: 200, body: board({ backlog: [IDEA_CARD] }) },
      [`POST /api/v1/tests/${IDEA_CARD.id}/design`]: { status: 200, body: {} },
    })
    const { router } = renderApp({ path: '/tests' })

    fireEvent.click(await screen.findByRole('button', { name: 'В дизайн' }))
    await waitFor(() => expect(router.state.location.pathname).toBe(`/tests/${IDEA_CARD.id}`))
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(1)
  })
})
