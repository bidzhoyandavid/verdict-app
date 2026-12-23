import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ANALYST_ID, board, ME, stubApi, TEST_CARD, TESTS_ROUTES } from '@/test/api'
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
})
