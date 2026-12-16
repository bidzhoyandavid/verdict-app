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
  permissions: ['company.view', 'members.manage', 'teams.manage', 'company.context.edit'],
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
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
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
