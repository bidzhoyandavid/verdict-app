import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { addDays, daysBetween, formatDay } from '@/lib/days'
import {
  apiError,
  CHAT_REPLY,
  DESIGN_ROUTES,
  type Handler,
  ME,
  stubApi,
  stubEventSource,
  TEST_ID,
  TEST_IN_DESIGN,
} from '@/test/api'
import { renderApp } from '@/test/render'

const API = `/api/v1/tests/${TEST_ID}`
const APPROVED = {
  ...TEST_IN_DESIGN,
  status: 'approved',
  column: 'development',
  can_edit: false,
  missing_answers: [],
}
const RUNNING = { ...APPROVED, status: 'running', column: 'running' }
const NO_TASK = {
  revision: 0,
  flag_key: '',
  summary: '',
  logging: '',
  acceptance: '',
  parameters: {
    platform: 'ios',
    variants: 2,
    shares: [0.8, 0.2],
    randomization_unit: 'user',
    audience: 'Все пользователи',
    exclusions: '',
    duration_days: 14,
    planned_start: '2027-01-15',
    plan_version: 2,
  },
  outdated: false,
  can_edit: true,
  updated_by: null as string | null,
  updated_at: null as string | null,
}
const TASK = {
  ...NO_TASK,
  revision: 3,
  flag_key: 'green-button',
  summary: 'Зелёная кнопка в варианте B',
  logging: 'exposure: user_id, variant, ts',
  acceptance: 'Флаг выключается без релиза',
  updated_by: ME.id,
  updated_at: '2026-12-18T10:00:00Z',
}
const RUN = {
  timezone: 'Europe/Moscow',
  today: '2026-12-18',
  planned_start: '2027-01-15',
  started_on: null as string | null,
  planned_stop: null as string | null,
  duration_days: 14 as number | null,
  stopped_at: null as string | null,
  stop_reason: null as string | null,
  stop_details: '',
  decision_overdue: false,
  can_manage: true,
  can_decide: false,
  can_withdraw: false,
  changes: [] as unknown[],
}
const LIVE = { ...RUN, started_on: '2026-12-14', planned_stop: '2026-12-28' }

/** Открыть тест. `state` меняется по ходу — как на сервере. */
function open(
  state: { test?: object; task?: object; run?: object },
  more: Record<string, Handler> = {},
) {
  const events = stubEventSource()
  const calls = stubApi({
    ...DESIGN_ROUTES,
    [`GET ${API}`]: () => ({ status: 200, body: state.test ?? APPROVED }),
    [`GET ${API}/dev-task`]: () => ({ status: 200, body: state.task ?? TASK }),
    [`GET ${API}/run`]: () => ({ status: 200, body: state.run ?? RUN }),
    [`GET ${API}/messages`]: {
      status: 200,
      body: { messages: [], pending_question: null, tokens_used: 0 },
    },
    ...more,
  })
  const sent = (method: string, path: string) =>
    calls.filter((call) => call.method === method && call.path === `${API}${path}`)
  const user = userEvent.setup()
  return { events, sent, user, ...renderApp({ path: `/tests/${TEST_ID}` }) }
}

afterEach(() => vi.restoreAllMocks())

describe('[stage6] задача на разработку (S16)', () => {
  it('черновик просят кнопкой, и он появляется вслед за ассистентом', async () => {
    const state: { task: object } = { task: NO_TASK }
    const { user, events, sent } = open(state, {
      [`POST ${API}/messages`]: { status: 201, body: CHAT_REPLY },
    })
    await user.click(await screen.findByRole('button', { name: 'Собрать с ассистентом' }))
    expect(sent('POST', '/messages')[0]?.body).toEqual({
      text: 'Собери задачу на разработку из одобренного плана.',
    })
    expect(screen.queryByRole('button', { name: 'Скопировать' })).not.toBeInTheDocument()

    state.task = TASK
    events.last?.emit({ ...CHAT_REPLY, id: 'tool-1', role: 'tool', text: '{}', context: {} })
    expect(await screen.findByDisplayValue('Зелёная кнопка в варианте B')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Собрать с ассистентом' })).not.toBeInTheDocument()
  })

  it('отправляет только изменённый раздел и версию, которую видели', async () => {
    const state: { task: object } = { task: TASK }
    const { user, sent } = open(state, {
      [`PUT ${API}/dev-task`]: () => {
        state.task = { ...TASK, revision: 4, logging: 'order' }
        return { status: 200, body: state.task }
      },
    })
    const logging = await screen.findByLabelText('Логирование')
    await user.clear(logging)
    await user.type(logging, 'order')
    expect(screen.getByRole('button', { name: 'Скопировать' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Сохранить задачу' }))

    await waitFor(() => expect(screen.getByRole('button', { name: 'Скопировать' })).toBeEnabled())
    expect(sent('PUT', '/dev-task')[0]?.body).toEqual({ revision: 3, logging: 'order' })
    expect(logging).toHaveValue('order')
  })

  it('не затирает раздел, который тем временем переписал ассистент', async () => {
    const state: { task: object } = { task: TASK }
    const { user, sent } = open(state, {
      [`PUT ${API}/dev-task`]: () => {
        if (state.task !== TASK) return { status: 200, body: state.task }
        state.task = { ...TASK, revision: 4, summary: 'Текст ассистента' }
        return apiError(409, 'dev_task_stale', 'Задачу уже изменили.')
      },
    })
    await user.type(await screen.findByLabelText('Что сделать'), '!')
    await user.click(screen.getByRole('button', { name: 'Сохранить задачу' }))

    expect(await screen.findByText('Текст ассистента')).toBeInTheDocument()
    expect(screen.getByLabelText('Что сделать')).toHaveValue('Зелёная кнопка в варианте B!')
    expect(screen.getByRole('button', { name: 'Сохранить задачу' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Оставить мой' }))
    await user.click(screen.getByRole('button', { name: 'Сохранить задачу' }))
    await waitFor(() =>
      expect(sent('PUT', '/dev-task')[1]?.body).toEqual({
        revision: 4,
        summary: 'Зелёная кнопка в варианте B!',
      }),
    )
  })

  it('от своей правки можно отказаться в пользу нового текста', async () => {
    const state: { task: object } = { task: TASK }
    const { user, events } = open(state)
    await user.type(await screen.findByLabelText('Что сделать'), '!')
    state.task = { ...TASK, revision: 4, summary: 'Текст ассистента' }
    events.last?.emit({ ...CHAT_REPLY, id: 'tool-1', role: 'tool', text: '{}', context: {} })
    await user.click(await screen.findByRole('button', { name: 'Взять этот текст' }))
    expect(screen.getByLabelText('Что сделать')).toHaveValue('Текст ассистента')
  })

  it('копирует текст вместе с параметрами плана', async () => {
    const { user } = open({})
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue()
    await user.click(await screen.findByRole('button', { name: 'Скопировать' }))
    expect(await screen.findByText('Скопировано.')).toBeInTheDocument()

    const text = write.mock.calls[0]?.[0].replace(/\u00a0/g, ' ') ?? ''
    expect(text).toContain('# Зелёная кнопка оплаты\n\n## Что сделать\n\nЗелёная кнопка')
    expect(text).toContain('- Ключ флага: `green-button`')
    expect(text).toContain('- Доли вариантов: 80 % / 20 %')
    expect(text).toContain('- Срок, дней: 14')
    expect(text).toContain('## Логирование\n\nexposure: user_id, variant, ts')
    // Пустое поле плана в задачу не попадает.
    expect(text).not.toContain('Исключения')
  })

  it('без доступа к буферу показывает текст, чтобы взять его руками', async () => {
    const { user } = open({})
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
    await user.click(await screen.findByRole('button', { name: 'Скопировать' }))
    const field = await screen.findByLabelText(/Браузер не дал скопировать/)
    expect((field as HTMLTextAreaElement).value).toContain('green-button')
  })

  it('после смены плана просит перечитать текст', async () => {
    const state: { task: object } = { task: { ...TASK, outdated: true } }
    const { user, sent } = open(state, {
      [`PUT ${API}/dev-task`]: () => {
        state.task = { ...TASK, revision: 4 }
        return { status: 200, body: state.task }
      },
    })
    await user.click(await screen.findByRole('button', { name: 'Текст актуален' }))
    await waitFor(() => expect(screen.queryByText(/План изменился/)).not.toBeInTheDocument())
    expect(sent('PUT', '/dev-task')[0]?.body).toEqual({ revision: 3 })
  })

  it('посторонний читает и копирует, но не правит и не запускает', async () => {
    open({ task: { ...TASK, can_edit: false }, run: { ...RUN, can_manage: false } })
    expect(await screen.findByLabelText('Что сделать')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Скопировать' })).toBeEnabled()
    for (const name of ['Сохранить задачу', 'Отметить запуск', 'Отправить']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })
})

describe('[stage6] отметка запуска', () => {
  it('считает дату остановки из срока плана и открывает S10', async () => {
    const state: { test: object; run: object } = { test: APPROVED, run: RUN }
    const { user, sent } = open(state, {
      [`POST ${API}/launch`]: () => {
        Object.assign(state, { test: RUNNING, run: LIVE })
        return { status: 200, body: RUNNING }
      },
    })
    await user.click(await screen.findByRole('button', { name: 'Отметить запуск' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(dialog.getByLabelText('Дата запуска')).toHaveValue('2026-12-18')
    fireEvent.change(dialog.getByLabelText('Дата запуска'), { target: { value: '2026-12-14' } })
    expect(dialog.getByText(/Плановая остановка: 28 декабря 2026/)).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Тест запущен' }))

    expect(await screen.findByText('День 5 из 14')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent('POST', '/launch')[0]?.body).toEqual({
      started_on: '2026-12-14',
      planned_stop: null,
    })
  })

  it('без срока в плане спрашивает дату остановки; отказ сервера виден', async () => {
    const { user, sent } = open(
      { run: { ...RUN, duration_days: null } },
      { [`POST ${API}/launch`]: apiError(409, 'start_date_invalid', 'Дата запуска неверна.') },
    )
    await user.click(await screen.findByRole('button', { name: 'Отметить запуск' }))
    fireEvent.change(screen.getByLabelText('Плановая дата остановки'), {
      target: { value: '2026-12-30' },
    })
    await user.click(screen.getByRole('button', { name: 'Тест запущен' }))
    expect(await screen.findByText('Дата запуска неверна.')).toBeInTheDocument()
    expect(sent('POST', '/launch')[0]?.body).toEqual({
      started_on: '2026-12-18',
      planned_stop: '2026-12-30',
    })
  })

  it('с несохранённой задачей не запускает: потом её не поправить', async () => {
    const { user } = open({})
    await user.type(await screen.findByLabelText('Что сделать'), '!')
    await user.click(screen.getByRole('button', { name: 'Отметить запуск' }))
    expect(await screen.findByText(/несохранённые правки/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Тест запущен' })).toBeDisabled()
  })

  it('пока изменение плана ждёт решения, запуск закрыт', async () => {
    open({ run: { ...RUN, changes: [{ id: 'c1', status: 'pending' }] } })
    expect(await screen.findByText(/до него тест не запустить/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Отметить запуск' })).toBeDisabled()
  })
})

describe('[stage6] тест идёт (S10)', () => {
  it('показывает даты, ход, предупреждение, план и задачу', async () => {
    open({ test: RUNNING, run: LIVE, task: { ...TASK, can_edit: false } })
    expect(await screen.findByText('14 декабря 2026 г.')).toBeInTheDocument()
    expect(screen.getByText('28 декабря 2026 г.')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('value', '5')
    expect(screen.getByText(/Не делайте выводов до даты остановки/)).toBeInTheDocument()
    expect(screen.getByLabelText('Ожидаемый эффект')).toBeDisabled()
    expect(await screen.findByLabelText('Логирование')).toBeDisabled()
  })

  it('просроченное решение по изменению объясняет, почему тест не закончился', async () => {
    const changes = [{ id: 'c1', status: 'pending' }]
    open({
      test: RUNNING,
      run: { ...LIVE, today: '2026-12-30', decision_overdue: true, changes },
    })
    expect(await screen.findByText(/Дата остановки наступила/)).toBeInTheDocument()
    // Ход не убегает за срок.
    expect(screen.getByText('День 14 из 14')).toBeInTheDocument()
  })

  it('остановленный досрочно показывает причину и сутки по поясу компании', async () => {
    open({
      test: { ...RUNNING, status: 'stopped_early', column: 'decision' },
      run: {
        ...LIVE,
        // В Москве это уже 17 декабря.
        stopped_at: '2026-12-16T22:30:00Z',
        stop_reason: 'harm',
        stop_details: 'Упала оплата',
      },
    })
    expect(await screen.findByText('Упала оплата')).toBeInTheDocument()
    expect(screen.getByText('Сбой или вред')).toBeInTheDocument()
    expect(screen.getByText('17 декабря 2026 г.')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('по сроку сообщает, что пора анализировать', async () => {
    open({ test: { ...RUNNING, status: 'analysis_due', column: 'analysis' }, run: LIVE })
    expect(await screen.findByText(/пора анализировать/)).toBeInTheDocument()
  })
})

describe('[stage6] даты', () => {
  it('считает сутки без оглядки на пояс браузера и переводы часов', () => {
    expect(addDays('2026-12-25', 14)).toBe('2027-01-08')
    expect(daysBetween('2026-03-28', '2026-03-30')).toBe(2)
    expect(formatDay('2026-12-18', 'en')).toBe('December 18, 2026')
  })
})
