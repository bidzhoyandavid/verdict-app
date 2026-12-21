import type { paths } from './schema'

/** Ошибка API в формате бэкенда (tech-spec 8): code — для ветвления, message — для человека. */
export class ApiError extends Error {
  status: number
  code: string
  details: Record<string, unknown>

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

export const API_PREFIX = '/api/v1'
const CSRF_COOKIE = 'verdict_csrf'
const CSRF_HEADER = 'x-csrf-token'
const SAFE_METHODS = new Set(['GET', 'HEAD'])

function csrfToken(): string {
  const pair = document.cookie.split('; ').find((part) => part.startsWith(`${CSRF_COOKIE}=`))
  return pair ? decodeURIComponent(pair.slice(CSRF_COOKIE.length + 1)) : ''
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
  /** Язык интерфейса: на нём бэкенд вернёт тексты ошибок (A7). */
  locale?: string
}

/**
 * Запрос к API. Сессия — в HttpOnly-cookie, поэтому токенов здесь нет; для
 * изменяющих методов добавляется заголовок CSRF из cookie (tech-spec 7).
 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers: Record<string, string> = { accept: 'application/json' }
  // Файл уходит формой: границу частей в content-type проставит сам браузер.
  const form = options.body instanceof FormData
  if (options.body !== undefined && !form) headers['content-type'] = 'application/json'
  if (!SAFE_METHODS.has(method)) headers[CSRF_HEADER] = csrfToken()
  if (options.locale) headers['accept-language'] = options.locale

  const response = await fetch(`${API_PREFIX}${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    signal: options.signal,
    body:
      options.body === undefined
        ? undefined
        : form
          ? (options.body as FormData)
          : JSON.stringify(options.body),
  })

  if (response.status === 204) return undefined as T
  const payload: unknown = await response.json().catch(() => null)
  if (!response.ok) throw toError(response.status, payload)
  return payload as T
}

function toError(status: number, payload: unknown): ApiError {
  const body = (payload ?? {}) as { code?: string; message?: string; details?: unknown }
  return new ApiError(
    status,
    body.code ?? 'http_error',
    body.message ?? `HTTP ${status}`,
    (body.details ?? {}) as Record<string, unknown>,
  )
}

/** Тело ответа эндпоинта по сгенерированной схеме: `Json<'/auth/me', 'get'>`. */
export type Json<P extends keyof paths, M extends keyof paths[P]> = paths[P][M] extends {
  responses: { 200: { content: { 'application/json': infer R } } }
}
  ? R
  : paths[P][M] extends {
        responses: { 201: { content: { 'application/json': infer R } } }
      }
    ? R
    : never

/** Тело запроса эндпоинта по схеме. */
export type Payload<P extends keyof paths, M extends keyof paths[P]> = paths[P][M] extends {
  requestBody: { content: { 'application/json': infer B } }
}
  ? B
  : never
