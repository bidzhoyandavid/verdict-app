import { vi } from 'vitest'

export interface StubResponse {
  status: number
  body?: unknown
}

export interface Call {
  method: string
  path: string
  body: unknown
  headers: Record<string, string>
}

export type Handler = StubResponse | ((call: Call) => StubResponse)

export const READY = {
  status: 'ready',
  version: '0.1.0',
  checks: { database: { ok: true, reason: '' } },
}

export const ME = {
  id: '11111111-1111-7111-8111-111111111111',
  email: 'owner@example.com',
  name: 'Анна',
  role: 'owner',
  locale: 'ru',
  company: { id: '22222222-2222-7222-8222-222222222222', name: 'Acme' },
  permissions: [
    'company.view',
    'members.manage',
    'teams.manage',
    'company.context.edit',
    'connections.manage',
  ],
}

/**
 * Заглушка сети для тестов: ключ — «МЕТОД путь», значение — ответ или функция.
 * По умолчанию `/ready` отвечает «готово», а `/auth/me` — 401 («не вошёл»),
 * чтобы тест явно говорил, вошёл пользователь или нет.
 */
export function stubApi(
  routes: Record<string, Handler> = {},
  options: { ready?: StubResponse | 'network-error' } = {},
): Call[] {
  const calls: Call[] = []
  const ready = options.ready ?? { status: 200, body: READY }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = typeof input === 'string' ? input : input.toString()
      const method = (init?.method ?? 'GET').toUpperCase()
      const call: Call = {
        method,
        path,
        body:
          init?.body instanceof FormData
            ? init.body
            : init?.body
              ? JSON.parse(String(init.body))
              : undefined,
        headers: Object.fromEntries(
          Object.entries((init?.headers ?? {}) as Record<string, string>).map(([key, value]) => [
            key.toLowerCase(),
            value,
          ]),
        ),
      }
      calls.push(call)

      if (path === '/ready') {
        if (ready === 'network-error') throw new TypeError('Failed to fetch')
        return json(ready)
      }

      const handler = routes[`${method} ${path}`]
      if (handler === undefined) {
        if (path === '/api/v1/auth/me') {
          return json({ status: 401, body: { code: 'unauthorized', message: 'Нужно войти.' } })
        }
        throw new Error(`в тесте нет заглушки для ${method} ${path}`)
      }
      return json(typeof handler === 'function' ? handler(call) : handler)
    }),
  )

  return calls
}

function json(response: StubResponse): Response {
  if (response.status === 204) return new Response(null, { status: 204 })
  return new Response(JSON.stringify(response.body ?? {}), {
    status: response.status,
    headers: { 'content-type': 'application/json' },
  })
}

/** Ошибка API в формате бэкенда (tech-spec 8). */
export function apiError(status: number, code: string, message: string): StubResponse {
  return { status, body: { code, message, details: {} } }
}

export const TEAM = {
  id: '33333333-3333-7333-8333-333333333333',
  name: 'Growth',
  key: 'GR',
  description: 'Рост выручки',
  member_count: 2,
  approver_ids: ['44444444-4444-7444-8444-444444444444'],
}

export const MEMBERS = {
  members: [
    {
      id: ME.id,
      email: ME.email,
      name: 'Анна',
      role: 'owner',
      locale: 'ru',
      state: 'active',
      team_ids: [TEAM.id],
      approver_team_ids: [],
      invite_expires_at: null,
    },
    {
      id: '44444444-4444-7444-8444-444444444444',
      email: 'analyst@example.com',
      name: 'Борис',
      role: 'analyst',
      locale: 'ru',
      state: 'active',
      team_ids: [TEAM.id],
      approver_team_ids: [TEAM.id],
      invite_expires_at: null,
    },
    {
      id: '55555555-5555-7555-8555-555555555555',
      email: 'product@example.com',
      name: '',
      role: 'product',
      locale: 'ru',
      state: 'invited',
      team_ids: [],
      approver_team_ids: [],
      invite_expires_at: '2026-12-31T00:00:00Z',
    },
  ],
}

export const COMPANY = {
  id: ME.company.id,
  name: ME.company.name,
  status: 'active',
  timezone: 'Europe/Moscow',
  context: { business: 'Доставка еды', data_notes: 'События в ClickHouse' },
}

/** Вошедший владелец и справочники компании — основа тестов экранов S2. */
export const ORG_ROUTES: Record<string, Handler> = {
  'GET /api/v1/auth/me': { status: 200, body: ME },
  'GET /api/v1/members': { status: 200, body: MEMBERS },
  'GET /api/v1/teams': { status: 200, body: { teams: [TEAM] } },
  'GET /api/v1/company': { status: 200, body: COMPANY },
}

/** Тот же набор, но вошедший — продакт: он только смотрит (раздел 16). */
export const PRODUCT_ROUTES: Record<string, Handler> = {
  ...ORG_ROUTES,
  'GET /api/v1/auth/me': {
    status: 200,
    body: { ...ME, role: 'product', permissions: ['company.view'] },
  },
}

export const CATALOG = [
  {
    schema: 'shop',
    table: 'orders',
    comment: 'Заказы',
    columns: [
      { name: 'id', type: 'bigint', comment: '' },
      { name: 'amount', type: 'numeric', comment: '' },
    ],
  },
  {
    schema: 'shop',
    table: 'users',
    comment: 'Пользователи',
    columns: [
      { name: 'id', type: 'bigint', comment: '' },
      { name: 'email', type: 'text', comment: 'Почта' },
    ],
  },
]

export const PASSED_REPORT = {
  ok: true,
  read_only: true,
  server_version: '16.4',
  schemas: 1,
  tables: 2,
  warnings: ['shop.users.email: похоже на персональные данные'],
  error: '',
  catalog: CATALOG,
}

export const CONNECTION = {
  id: '66666666-6666-7666-8666-666666666666',
  name: 'Витрина',
  driver: 'postgres',
  host: 'db.example.com',
  port: 5432,
  database: 'shop',
  username: 'verdict_ro',
  status: 'active',
  options: {},
  tested_at: '2026-12-17T10:00:00Z',
  test_ok: true,
  test_report: PASSED_REPORT,
  visible_tables: 1,
  created_at: '2026-12-17T10:00:00Z',
}

export const LIMITS = {
  timeout_seconds: 60,
  max_result_rows: 10000,
  max_scanned_rows: 50000000,
  max_scanned_bytes: 21474836480,
  max_check_bytes: 1073741824,
}

/** Вошедший владелец и одно подключение — основа тестов экрана S3. */
export const WAREHOUSE_ROUTES: Record<string, Handler> = {
  'GET /api/v1/auth/me': { status: 200, body: ME },
  'GET /api/v1/warehouse/connections': { status: 200, body: { connections: [CONNECTION] } },
  'GET /api/v1/warehouse/limits': { status: 200, body: LIMITS },
  [`GET /api/v1/warehouse/connections/${CONNECTION.id}/tables`]: {
    status: 200,
    body: { tables: [{ schema: 'shop', table: 'orders', excluded_columns: [] }] },
  },
}

export const RUN_ID = '88888888-8888-7888-8888-888888888888'

export const VERSION = {
  id: '99999999-9999-7999-8999-999999999999',
  number: 1,
  sql: 'SELECT id AS unit_id, 1 AS value FROM shop.orders WHERE created_at >= {start} AND created_at < {end}',
  dialect: 'postgres',
  connection_id: CONNECTION.id,
  params: ['start', 'end'],
  created_by: ME.id,
  created_at: '2026-12-17T10:00:00Z',
  verified_by: null,
  verified_at: null,
}

export const METRIC = {
  id: 'aaaaaaaa-aaaa-7aaa-8aaa-aaaaaaaaaaaa',
  name: 'Конверсия в заказ',
  aliases: ['CR'],
  definition: 'Доля пользователей, сделавших заказ',
  unit: 'user',
  metric_type: 'proportion',
  direction: 'up',
  status: 'active',
  sql_status: 'needs_check',
  version_count: 1,
  created_by: ME.id,
  created_at: '2026-12-17T10:00:00Z',
  archived_at: null,
}

export const METRIC_CARD = {
  ...METRIC,
  versions: [VERSION],
  /** Вошедший владелец — чтобы тест мог подменить ему права одной строкой. */
  me: { ...ME, permissions: [...ME.permissions, 'catalog.manage'] },
}

/** Вошедший владелец, одна метрика и подключение — основа тестов S4 и S4b. */
export const CATALOG_ROUTES: Record<string, Handler> = {
  'GET /api/v1/auth/me': { status: 200, body: METRIC_CARD.me },
  'GET /api/v1/warehouse/connections': { status: 200, body: { connections: [CONNECTION] } },
  'GET /api/v1/catalog/metrics?include_archived=false': {
    status: 200,
    body: { metrics: [METRIC] },
  },
  [`GET /api/v1/catalog/metrics/${METRIC.id}`]: { status: 200, body: METRIC_CARD },
}

/** Тот же набор, но вошедший — продакт: он предлагает, а не меняет (раздел 16). */
export const PRODUCT_CATALOG_ROUTES: Record<string, Handler> = {
  ...CATALOG_ROUTES,
  'GET /api/v1/auth/me': {
    status: 200,
    body: { ...ME, role: 'product', permissions: ['company.view', 'catalog.propose'] },
  },
  'POST /api/v1/catalog/metrics': {
    status: 201,
    body: { ...METRIC_CARD, status: 'proposed' },
  },
}

export const EXAMPLE_VERSION = {
  id: 'bbbbbbbb-bbbb-7bbb-8bbb-bbbbbbbbbbbb',
  number: 2,
  when_to_use: 'Когда нужна конверсия по дням',
  sql: 'SELECT date, count(*) FROM shop.orders GROUP BY date',
  dialect: 'postgres',
  connection_id: CONNECTION.id,
  tables: ['shop.orders'],
  params: [],
  created_by: ME.id,
  created_at: '2026-12-17T10:00:00Z',
  verified_by: null,
  verified_at: null,
}

export const EXAMPLE = {
  id: 'cccccccc-cccc-7ccc-8ccc-cccccccccccc',
  title: 'Заказы по дням',
  status: 'active',
  sql_status: 'needs_check',
  version_count: 2,
  tables: ['shop.orders'],
  origin: {},
  created_by: ME.id,
  created_at: '2026-12-17T10:00:00Z',
  archived_at: null,
}

export const EXAMPLE_CARD = {
  ...EXAMPLE,
  versions: [
    EXAMPLE_VERSION,
    { ...EXAMPLE_VERSION, id: 'dddddddd-dddd-7ddd-8ddd-dddddddddddd', number: 1 },
  ],
}

export const EXAMPLE_DIFF = {
  version_id: EXAMPLE_VERSION.id,
  version_number: 2,
  compared_to_id: 'dddddddd-dddd-7ddd-8ddd-dddddddddddd',
  compared_to_number: 1,
  sql_diff: ['- GROUP BY 1', '+ GROUP BY date'],
  when_to_use_diff: [],
  tables_added: [],
  tables_removed: [],
}

/** Вошедший владелец, один пример и подключение — основа тестов S5 и S5b. */
export const EXAMPLES_ROUTES: Record<string, Handler> = {
  'GET /api/v1/auth/me': { status: 200, body: METRIC_CARD.me },
  'GET /api/v1/warehouse/connections': { status: 200, body: { connections: [CONNECTION] } },
  'GET /api/v1/catalog/examples?include_archived=false': {
    status: 200,
    body: { examples: [EXAMPLE] },
  },
  [`GET /api/v1/catalog/examples/${EXAMPLE.id}`]: { status: 200, body: EXAMPLE_CARD },
  [`GET /api/v1/catalog/examples/${EXAMPLE.id}/versions/${EXAMPLE_VERSION.id}/diff`]: {
    status: 200,
    body: EXAMPLE_DIFF,
  },
}

export const TEST_ID = 'bbbbbbbb-bbbb-7bbb-8bbb-bbbbbbbbbbbb'

/** Карточка канбана (S6): тест в дизайне у вошедшего. */
export const TEST_CARD = {
  id: TEST_ID,
  code: 'GR-001',
  name: 'Зелёная кнопка оплаты',
  change: 'Кнопка оплаты становится зелёной',
  rejected_at: null,
  rejected_reason: '',
  status: 'design',
  column: 'design',
  team_id: TEAM.id,
  author_id: ME.id,
  reviewer_id: null,
  waiting_on: [ME.id],
  turn: 'author' as const,
  overdue: false,
  primary_metric_id: METRIC.id,
  platform: 'ios',
  planned_start: '2027-01-15',
  waiting_days: 0,
  status_changed_at: '2026-12-18T10:00:00Z',
}

/** Идея в бэклоге: номера ещё нет, метрика не выбрана. */
export const IDEA_CARD = {
  ...TEST_CARD,
  id: 'cccccccc-cccc-7ccc-8ccc-cccccccccccc',
  code: null,
  name: 'Идея про онбординг',
  status: 'backlog',
  column: 'backlog',
  waiting_on: [],
  turn: 'nobody' as const,
  primary_metric_id: null,
  planned_start: null,
  // Лежит четвёртый день, но идея никого не ждёт — карточка не краснеет (S6).
  waiting_days: 4,
  overdue: false,
}

const EMPTY_COLUMNS = [
  'backlog',
  'design',
  'design_review',
  'development',
  'running',
  'analysis',
  'decision',
].map((column) => ({ column, count: 0, tests: [] as unknown[] }))

export function board(
  cards: Record<string, unknown[]> = {},
  today = '2026-12-18',
): { today: string; columns: unknown[] } {
  return {
    today,
    columns: EMPTY_COLUMNS.map((column) => {
      const tests = cards[column.column] ?? []
      return { ...column, count: tests.length, tests }
    }),
  }
}

export const TEST_DETAIL = {
  ...TEST_CARD,
  hypothesis: 'Зелёная заметнее, заказов больше',
  audience: 'Все пользователи',
  can_edit: true,
  review_taken_at: null,
  missing_form: [],
  missing_answers: ['expected_effect', 'randomization_unit'],
  plan: null,
  plan_versions: 0,
}

/** Доска с двумя тестами, команды и метрики — основа тестов S6 и S7. */
export const TESTS_ROUTES: Record<string, Handler> = {
  'GET /api/v1/auth/me': {
    status: 200,
    body: { ...ME, permissions: [...ME.permissions, 'tests.manage', 'tests.view'] },
  },
  'GET /api/v1/members': { status: 200, body: MEMBERS },
  'GET /api/v1/teams': { status: 200, body: { teams: [TEAM] } },
  'GET /api/v1/catalog/metrics?include_archived=false': {
    status: 200,
    body: { metrics: [METRIC] },
  },
  'GET /api/v1/tests': { status: 200, body: board({ design: [TEST_CARD], backlog: [IDEA_CARD] }) },
  [`GET /api/v1/tests/${TEST_ID}`]: { status: 200, body: TEST_DETAIL },
}

/** Пустая доска и пустые справочники: нужна экранам, где тестов нет вовсе. */
export const EMPTY_BOARD_ROUTES: Record<string, Handler> = {
  'GET /api/v1/teams': { status: 200, body: { teams: [TEAM] } },
  'GET /api/v1/tests': { status: 200, body: board() },
}

export const PLAN_VERSION = {
  id: 'dddddddd-dddd-7ddd-8ddd-dddddddddddd',
  number: 2,
  plan: {
    randomization_unit: 'user',
    baseline_value: 0.12,
    units_per_day: 5000,
    audience: 'Все пользователи',
  },
  estimate: {
    metric_type: 'proportion',
    baseline: 0.12,
    mde_absolute: 0.012,
    mde_relative: 0.1,
    alpha: 0.05,
    power: 0.8,
    comparisons: 1,
    alpha_per_comparison: 0.05,
    sample_per_group: 11000,
    sample_total: 22000,
    days: 5,
    units_per_day: 5000,
    shares: [0.5, 0.5],
  },
  answers: { expected_effect: 0.1, randomization_unit: 'user' },
  metric_version_id: null,
  example_version_id: null,
  baseline_run_id: null,
  created_by: ME.id,
  created_at: '2026-12-18T10:00:00Z',
  frozen_at: null,
}

/** Тест в дизайне с планом и предрасчётом — основа тестов S8. */
export const TEST_IN_DESIGN = {
  ...TEST_DETAIL,
  missing_answers: ['guardrails', 'exclusions', 'variants'],
  plan: PLAN_VERSION,
  plan_versions: 2,
}

export const ANALYST_ID = '44444444-4444-7444-8444-444444444444'

/** Проверка ещё не начата: в пуле один аналитик, рисков нет. */
export const REVIEW = {
  reviewer_id: null as string | null,
  taken_at: null as string | null,
  comment: '',
  reviewers: [{ user_id: ANALYST_ID, open_reviews: 2 }],
  fixed_reviewer_id: null as string | null,
  can_take: false,
  can_decide: false,
  attention: [] as unknown[],
  approvals: [] as unknown[],
}

export const CHAT_REPLY = {
  id: 'eeeeeeee-eeee-7eee-8eee-eeeeeeeeeeee',
  role: 'user',
  text: 'Хотим проверить зелёную кнопку',
  context: {},
  author_id: ME.id,
  created_at: '2026-12-18T10:00:00Z',
}

/** Вопрос ассистента: шаг остановлен, пока на него не ответят (HITL, T10). */
export const CHAT_QUESTION = {
  id: 'ffffffff-ffff-7fff-8fff-ffffffffffff',
  role: 'assistant',
  text: 'На чём рандомизируем — пользователь или сессия?',
  context: { kind: 'question' },
  author_id: null,
  created_at: '2026-12-18T10:00:05Z',
}

export const CHAT = {
  messages: [CHAT_REPLY, CHAT_QUESTION],
  pending_question: CHAT_QUESTION,
  tokens_used: 1200,
}

export const OVERLAP = {
  test_id: '99999999-9999-7999-8999-999999999999',
  name: 'Новый онбординг',
  status: 'running',
  reasons: ['same_metric', 'same_team'],
  level: 'warning',
}

export const SIMILAR = {
  test_id: '88888888-8888-7888-8888-888888888888',
  name: 'Кнопка оплаты крупнее',
  status: 'concluded',
  change: 'Кнопка крупнее',
  hypothesis: 'Заметнее — заказов больше',
  same_metric: true,
  same_team: true,
  expected_effect: 0.05,
  plan_version: 3,
}

/** Экран дизайна целиком: тест с планом, чат, пересечения и похожие. */
export const DESIGN_ROUTES: Record<string, Handler> = {
  ...TESTS_ROUTES,
  [`GET /api/v1/tests/${TEST_ID}`]: { status: 200, body: TEST_IN_DESIGN },
  [`GET /api/v1/tests/${TEST_ID}/messages`]: { status: 200, body: CHAT },
  [`GET /api/v1/tests/${TEST_ID}/review`]: { status: 200, body: REVIEW },
  [`GET /api/v1/tests/${TEST_ID}/plan/versions`]: { status: 200, body: [PLAN_VERSION] },
  'GET /api/v1/members': { status: 200, body: MEMBERS },
  [`GET /api/v1/tests/${TEST_ID}/overlaps`]: { status: 200, body: [OVERLAP] },
  [`GET /api/v1/tests/${TEST_ID}/similar`]: { status: 200, body: [SIMILAR] },
  [`GET /api/v1/tests/${TEST_ID}/assignment-checks`]: { status: 200, body: [] },
}

/** Последняя «Проверить назначения»: две группы, выводов нет. */
export const ASSIGNMENT_CHECK = {
  id: 'cccccccc-cccc-7ccc-8ccc-cccccccccccc',
  status: 'done',
  sql: 'SELECT …',
  estimate_rows: 2000,
  estimate_bytes: null,
  over_limit: false,
  variants: [
    { variant: 'control', units: 1000, crossed: 0 },
    { variant: 'variant', units: 1000, crossed: 0 },
  ],
  units: 2000,
  crossed: 0,
  segments: { country: 3 },
  first_at: '2026-12-01T10:00:00Z',
  last_at: '2026-12-02T10:00:00Z',
  findings: [] as string[],
  error_code: '',
  error_message: '',
  created_at: '2026-12-02T11:00:00Z',
  finished_at: '2026-12-02T11:00:05Z',
}

/** Поток сообщений в тестах: настоящего EventSource в jsdom нет. */
export class FakeEventSource {
  static last: FakeEventSource | null = null
  url: string
  closed = false
  private listeners = new Map<string, ((event: Event) => void)[]>()

  constructor(url: string) {
    this.url = url
    FakeEventSource.last = this
  }

  addEventListener(type: string, listener: (event: Event) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener])
  }

  close(): void {
    this.closed = true
  }

  /** Прислать сообщение так, как его шлёт сервер: событие `message` с JSON. */
  emit(payload: unknown): void {
    const event = new MessageEvent('message', { data: JSON.stringify(payload) })
    for (const listener of this.listeners.get('message') ?? []) listener(event)
  }
}

export function stubEventSource(): typeof FakeEventSource {
  FakeEventSource.last = null
  vi.stubGlobal('EventSource', FakeEventSource)
  return FakeEventSource
}
