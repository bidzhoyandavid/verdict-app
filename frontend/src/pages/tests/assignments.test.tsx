import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ASSIGNMENT_CHECK,
  DESIGN_ROUTES,
  stubApi,
  stubEventSource,
  TEST_DETAIL,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

const API = `/api/v1/tests/${TEST_ID}`
const PATH = `/tests/${TEST_ID}`

function withPlan(plan: object) {
  return {
    status: 200,
    body: {
      ...TEST_IN_DESIGN,
      plan: { ...TEST_IN_DESIGN.plan, plan: { ...TEST_IN_DESIGN.plan.plan, ...plan } },
    },
  }
}

describe('[stage7] назначения в плане (S8)', () => {
  it('показывает сохранённые поля, срезы — строкой через запятую', async () => {
    stubEventSource()
    stubApi({
      ...DESIGN_ROUTES,
      [`GET ${API}`]: withPlan({
        assignment_table: 'shop.experiment_assignment',
        control_variant: 'control',
        segment_columns: ['country', 'platform'],
      }),
    })
    renderApp({ path: PATH })

    await screen.findByRole('heading', { level: 1, name: TEST_DETAIL.name })
    expect(screen.getByLabelText('Таблица назначений')).toHaveValue('shop.experiment_assignment')
    expect(screen.getByLabelText('Контрольная группа')).toHaveValue('control')
    expect(screen.getByLabelText('Колонки сегментов')).toHaveValue('country, platform')
  })

  it('правка уходит полями плана: срезы — списком, очищенное поле — пустой строкой', async () => {
    stubEventSource()
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`GET ${API}`]: withPlan({ experiment_key: 'old-key' }),
      [`PATCH ${API}/plan`]: { status: 200, body: TEST_IN_DESIGN },
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    await user.type(
      await screen.findByLabelText('Таблица назначений'),
      'shop.experiment_assignment',
    )
    await user.type(screen.getByLabelText('Колонки сегментов'), ' country, ,platform ')
    await user.clear(screen.getByLabelText('Ключ теста'))
    await user.click(screen.getByRole('button', { name: 'Сохранить и пересчитать' }))

    await waitFor(() => expect(calls.some((call) => call.method === 'PATCH')).toBe(true))
    expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
      fields: {
        assignment_table: 'shop.experiment_assignment',
        segment_columns: ['country', 'platform'],
        experiment_key: '',
      },
      answers: {},
      recompute: true,
    })
  })

  it('«Проверить назначения» закрыта, пока план не сохранён', async () => {
    stubEventSource()
    stubApi(DESIGN_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: PATH })

    const check = await screen.findByRole('button', { name: 'Проверить назначения' })
    expect(check).toBeEnabled()
    await user.type(screen.getByLabelText('Колонка единицы'), 'user_id')
    expect(check).toBeDisabled()
    expect(screen.getByText(/Сначала сохраните план/)).toBeInTheDocument()
  })

  it('запускает проверку и показывает единицы по вариантам', async () => {
    stubEventSource()
    let started = false
    const calls = stubApi({
      ...DESIGN_ROUTES,
      [`GET ${API}/assignment-checks`]: () => ({
        status: 200,
        body: started ? [ASSIGNMENT_CHECK] : [],
      }),
      [`POST ${API}/assignment-checks`]: () => {
        started = true
        return { status: 202, body: ASSIGNMENT_CHECK }
      },
    })
    const user = userEvent.setup()
    renderApp({ path: PATH })

    await user.click(await screen.findByRole('button', { name: 'Проверить назначения' }))
    expect(
      calls.some((call) => call.method === 'POST' && call.path.endsWith('/assignment-checks')),
    ).toBe(true)

    const table = await screen.findByRole('table', { name: 'Единицы по вариантам' })
    expect(within(table).getByText('control')).toBeInTheDocument()
    expect(within(table).getAllByText(/1\s?000/)).toHaveLength(2)
    expect(screen.getByText('Назначения в порядке.')).toBeInTheDocument()
    expect(screen.getByText('Срез country: значений — 3')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Проверить ещё раз' })).toBeInTheDocument()
  })

  it('выводы кода показываются текстом', async () => {
    stubEventSource()
    stubApi({
      ...DESIGN_ROUTES,
      [`GET ${API}/assignment-checks`]: {
        status: 200,
        body: [{ ...ASSIGNMENT_CHECK, findings: ['control_missing', 'units_in_several_variants'] }],
      },
    })
    renderApp({ path: PATH })

    expect(
      await screen.findByText('Контрольной группы нет среди вариантов', { exact: false }),
    ).toBeInTheDocument()
    expect(screen.getByText(/в нескольких вариантах/i, { selector: 'li' })).toBeInTheDocument()
  })
})
