import { render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { Providers } from '@/app/providers'
import { createQueryClient } from '@/app/query-client'
import { routes } from '@/app/router'
import { createI18n, type Locale } from '@/i18n'

/**
 * Приложение целиком на заданном адресе — как в браузере, но без сети.
 * `hash` нужен экранам со ссылкой из письма: токен они берут из фрагмента.
 */
export function renderApp({
  path = '/',
  locale = 'ru',
  hash = '',
}: { path?: string; locale?: Locale; hash?: string } = {}) {
  globalThis.location.hash = hash
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const result = render(
    <Providers i18n={createI18n(locale)} queryClient={createQueryClient()}>
      <RouterProvider router={router} />
    </Providers>,
  )
  return { ...result, router }
}
