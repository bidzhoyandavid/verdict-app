import { render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { vi } from 'vitest'

import { Providers } from '@/app/providers'
import { createQueryClient } from '@/app/query-client'
import { routes } from '@/app/router'
import { createI18n, type Locale } from '@/i18n'

/** Приложение целиком на заданном адресе — как в браузере, но без сети. */
export function renderApp({ path = '/', locale = 'ru' }: { path?: string; locale?: Locale } = {}) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const result = render(
    <Providers i18n={createI18n(locale)} queryClient={createQueryClient()}>
      <RouterProvider router={router} />
    </Providers>,
  )
  return { ...result, router }
}

export function stubReady(response: { status: number; body?: unknown } | 'network-error') {
  const fetchMock = async () => {
    if (response === 'network-error') throw new TypeError('Failed to fetch')
    return new Response(JSON.stringify(response.body ?? {}), {
      status: response.status,
      headers: { 'content-type': 'application/json' },
    })
  }
  vi.stubGlobal('fetch', vi.fn(fetchMock))
}
