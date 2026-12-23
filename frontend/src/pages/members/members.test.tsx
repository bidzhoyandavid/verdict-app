import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { apiError, COMPANY, MEMBERS, ORG_ROUTES, PRODUCT_ROUTES, stubApi, TEAM } from '@/test/api'
import { renderApp } from '@/test/render'

describe('[stage1] участники и роли (S2)', () => {
  it('показывает команды и участников со статусами', async () => {
    stubApi(ORG_ROUTES)
    renderApp({ path: '/settings/members' })

    expect(await screen.findByRole('link', { name: 'Growth' })).toBeInTheDocument()
    expect(screen.getByText('2 участн. · 1 одобряющих')).toBeInTheDocument()

    const table = screen.getByRole('table')
    expect(within(table).getByText('analyst@example.com')).toBeInTheDocument()
    expect(within(table).getByText('Приглашение отправлено')).toBeInTheDocument()
    expect(within(table).getAllByText('Growth')).toHaveLength(2)
  })

  it('продакт видит таблицу, но не видит кнопок изменения', async () => {
    stubApi(PRODUCT_ROUTES)
    renderApp({ path: '/settings/members' })

    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Пригласить' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Команда' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Изменить' })).not.toBeInTheDocument()
  })

  it('приглашает по списку почт с ролью, командой и языком письма (S2b-2)', async () => {
    const calls = stubApi({
      ...ORG_ROUTES,
      'POST /api/v1/members/invite': { status: 201, body: { members: [] } },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    await user.click(await screen.findByRole('button', { name: 'Пригласить' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Почты'), 'anna@example.com, boris@example.com')
    await user.selectOptions(within(dialog).getByLabelText('Роль'), 'analyst')
    await user.click(within(dialog).getByRole('checkbox', { name: 'Growth' }))
    await user.selectOptions(within(dialog).getByLabelText('Язык письма'), 'en')
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }))

    await waitFor(() =>
      expect(calls.find((call) => call.path.endsWith('/members/invite'))?.body).toEqual({
        emails: ['anna@example.com', 'boris@example.com'],
        role: 'analyst',
        team_ids: [TEAM.id],
        locale: 'en',
      }),
    )
  })

  it('занятая почта — сообщение бэкенда, окно остаётся открытым', async () => {
    stubApi({
      ...ORG_ROUTES,
      'POST /api/v1/members/invite': apiError(
        409,
        'email_in_company',
        'Этот человек уже в вашей компании.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    await user.click(await screen.findByRole('button', { name: 'Пригласить' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Почты'), 'analyst@example.com')
    await user.click(within(dialog).getByRole('button', { name: 'Отправить' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Этот человек уже в вашей компании.',
    )
  })

  it('меняет роль и команды участника', async () => {
    const calls = stubApi({
      ...ORG_ROUTES,
      [`PATCH /api/v1/members/${MEMBERS.members[1]!.id}`]: { status: 204 },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    const table = await screen.findByRole('table')
    const row = within(table).getByText('analyst@example.com').closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'Изменить' }))
    const dialog = await screen.findByRole('dialog')
    await user.selectOptions(within(dialog).getByLabelText('Роль'), 'product')
    await user.click(within(dialog).getByRole('checkbox', { name: 'Growth' }))
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
        role: 'product',
        team_ids: [],
      }),
    )
  })

  it('приглашение можно отправить повторно или отозвать', async () => {
    const invited = MEMBERS.members[2]!
    const calls = stubApi({
      ...ORG_ROUTES,
      [`POST /api/v1/members/${invited.id}/invite/resend`]: { status: 202 },
      [`POST /api/v1/members/${invited.id}/invite/revoke`]: { status: 204 },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    const table = await screen.findByRole('table')
    const row = within(table).getByText('product@example.com').closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'Отправить повторно' }))
    await user.click(within(row).getByRole('button', { name: 'Отозвать' }))

    await waitFor(() => {
      expect(calls.some((call) => call.path.endsWith('/invite/resend'))).toBe(true)
      expect(calls.some((call) => call.path.endsWith('/invite/revoke'))).toBe(true)
    })
  })

  it('последнего владельца отключить нельзя — показывает причину', async () => {
    stubApi({
      ...ORG_ROUTES,
      [`POST /api/v1/members/${MEMBERS.members[0]!.id}/disable`]: apiError(
        409,
        'last_owner',
        'В компании должен остаться хотя бы один владелец.',
      ),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    const table = await screen.findByRole('table')
    const row = within(table).getByText('owner@example.com').closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'Отключить' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('хотя бы один владелец')
  })
})

describe('[stage1] команды (S2b-1, S2b-3)', () => {
  it('создаёт команду с описанием и одобряющим', async () => {
    const calls = stubApi({ ...ORG_ROUTES, 'POST /api/v1/teams': { status: 201, body: TEAM } })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    await user.click(await screen.findByRole('button', { name: '+ Команда' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Retention')
    await user.type(within(dialog).getByLabelText('Сокращение'), 'rt')
    await user.type(within(dialog).getByLabelText('Описание'), 'Удержание')
    await user.click(within(dialog).getByRole('checkbox', { name: 'Борис' }))
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(
        calls.find((call) => call.path.endsWith('/teams') && call.method === 'POST')?.body,
      ).toEqual({
        name: 'Retention',
        key: 'RT',
        description: 'Удержание',
        approver_ids: [MEMBERS.members[1]!.id],
      }),
    )
  })

  it('в одобряющие нельзя выбрать продакта', async () => {
    stubApi(ORG_ROUTES)
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    await user.click(await screen.findByRole('button', { name: '+ Команда' }))
    const dialog = await screen.findByRole('dialog')

    expect(within(dialog).getByRole('checkbox', { name: 'Борис' })).toBeInTheDocument()
    expect(
      within(dialog).queryByRole('checkbox', { name: 'product@example.com' }),
    ).not.toBeInTheDocument()
  })

  it('занятое название команды — сообщение бэкенда', async () => {
    stubApi({
      ...ORG_ROUTES,
      'POST /api/v1/teams': apiError(409, 'team_name_taken', 'Команда с таким названием уже есть.'),
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/members' })

    await user.click(await screen.findByRole('button', { name: '+ Команда' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Название'), 'Growth')
    await user.click(within(dialog).getByRole('button', { name: 'Сохранить' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Команда с таким названием уже есть.',
    )
  })

  it('карточка команды показывает участников и кто одобряет (S2b-3)', async () => {
    stubApi({
      ...ORG_ROUTES,
      [`GET /api/v1/teams/${TEAM.id}`]: {
        status: 200,
        body: {
          ...TEAM,
          members: [
            {
              id: MEMBERS.members[0]!.id,
              name: 'Анна',
              email: MEMBERS.members[0]!.email,
              role: 'owner',
              state: 'active',
              approves: false,
            },
            {
              id: MEMBERS.members[1]!.id,
              name: 'Борис',
              email: 'analyst@example.com',
              role: 'analyst',
              state: 'active',
              approves: true,
            },
          ],
        },
      },
    })
    renderApp({ path: `/settings/teams/${TEAM.id}` })

    expect(await screen.findByRole('heading', { level: 1, name: 'Growth' })).toBeInTheDocument()
    expect(screen.getByText('Рост выручки')).toBeInTheDocument()
    expect(screen.getByText('Аналитик · одобряет')).toBeInTheDocument()
  })

  it('участника можно убрать из команды — состав уходит списком', async () => {
    const calls = stubApi({
      ...ORG_ROUTES,
      [`GET /api/v1/teams/${TEAM.id}`]: {
        status: 200,
        body: {
          ...TEAM,
          members: [
            {
              id: MEMBERS.members[0]!.id,
              name: 'Анна',
              email: MEMBERS.members[0]!.email,
              role: 'owner',
              state: 'active',
              approves: false,
            },
            {
              id: MEMBERS.members[1]!.id,
              name: 'Борис',
              email: 'analyst@example.com',
              role: 'analyst',
              state: 'active',
              approves: true,
            },
          ],
        },
      },
      [`PUT /api/v1/teams/${TEAM.id}/members`]: { status: 204 },
    })
    const user = userEvent.setup()
    renderApp({ path: `/settings/teams/${TEAM.id}` })

    const item = (await screen.findByText('Борис')).closest('li')!
    await user.click(within(item).getByRole('button', { name: 'Убрать' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
        user_ids: [MEMBERS.members[0]!.id],
      }),
    )
  })
})

describe('[stage1] контекст компании', () => {
  it('владелец видит сохранённый контекст и может его изменить', async () => {
    const calls = stubApi({
      ...ORG_ROUTES,
      'PUT /api/v1/company/context': {
        status: 200,
        body: { ...COMPANY, context: { business: 'Каршеринг', data_notes: 'Поездки в BigQuery' } },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/context' })

    const business = await screen.findByLabelText('Компания и продукт')
    expect(business).toHaveValue('Доставка еды')
    // Видно, сколько разделов ещё можно дописать.
    expect(screen.getByText(/Заполнено разделов: 2 из 8/)).toBeInTheDocument()

    await user.clear(business)
    await user.type(business, 'Каршеринг')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({
        business: 'Каршеринг',
        audience: '',
        funnel: '',
        goals: '',
        glossary: '',
        data_notes: 'События в ClickHouse',
        test_rules: '',
        seasonality: '',
      }),
    )
    expect(await screen.findByText('Сохранено.')).toBeInTheDocument()
  })

  it('[stage6] владелец меняет часовой пояс компании', async () => {
    const calls = stubApi({
      ...ORG_ROUTES,
      'PUT /api/v1/company/timezone': {
        status: 200,
        body: { ...COMPANY, timezone: 'Asia/Yekaterinburg' },
      },
    })
    const user = userEvent.setup()
    renderApp({ path: '/settings/context' })

    const zone = await screen.findByLabelText('Часовой пояс компании')
    expect(zone).toHaveValue('Europe/Moscow')
    const save = screen.getByRole('button', { name: 'Сохранить пояс' })
    expect(save).toBeDisabled()
    await user.selectOptions(zone, 'Asia/Yekaterinburg')
    await user.click(save)

    await waitFor(() =>
      expect(calls.find((call) => call.path === '/api/v1/company/timezone')?.body).toEqual({
        timezone: 'Asia/Yekaterinburg',
      }),
    )
    expect(await screen.findByText('Сохранено.')).toBeInTheDocument()
  })

  it('продакт контекст только читает', async () => {
    stubApi(PRODUCT_ROUTES)
    renderApp({ path: '/settings/context' })

    expect(await screen.findByLabelText('Компания и продукт')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Сохранить' })).not.toBeInTheDocument()
    expect(screen.getByText('Контекст меняют владелец и аналитик.')).toBeInTheDocument()
    expect(screen.getByLabelText('Часовой пояс компании')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Сохранить пояс' })).not.toBeInTheDocument()
  })
})
